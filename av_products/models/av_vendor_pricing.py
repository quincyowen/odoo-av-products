from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..tools.price_list_parser import STOCK_STATUS_VALUES

PRICE_FIELDS = ('dealer_cost', 'prompt_pay_cost', 'map_price', 'msrp')

SOURCE_TYPES = [
    ('manual', 'Manual Entry'),
    ('price_list', 'Vendor Price List'),
    ('dealer_site', 'Dealer Website'),
    ('api', 'Vendor API / Sync Feed'),
    ('legacy_import', 'Legacy CSV Import'),
    ('migration', 'Baseline (Migration)'),
]


class AvVendorPricing(models.Model):
    _name = 'av.vendor.pricing'
    _description = 'AV Vendor Pricing'
    _rec_name = 'vendor_sku'
    _order = 'product_template_id, effective_cost, id'

    _sql_constraints = [
        (
            'unique_product_vendor_sku',
            'unique(product_template_id, vendor_id, vendor_sku)',
            'This vendor SKU already exists for this product and vendor.'
        ),
    ]

    # ------------------------------------------------------------------
    # Original fields (unchanged)
    # ------------------------------------------------------------------
    product_template_id = fields.Many2one(
        'product.template',
        string='Product',
        required=True,
        ondelete='cascade',
        index=True,
    )

    vendor_id = fields.Many2one(
        'res.partner',
        string='Vendor',
        required=True,
        index=True,
        domain=[('supplier_rank', '>', 0)]
    )

    vendor_sku = fields.Char(string='Vendor SKU', required=True)

    dealer_cost = fields.Float(string='Dealer Cost')
    prompt_pay_cost = fields.Float(string='Prompt Pay Cost')
    map_price = fields.Float(string='MAP Price')
    msrp = fields.Float(string='MSRP')

    lead_time_days = fields.Integer(string='Lead Time (Days)')
    availability = fields.Char(string='Availability')
    notes = fields.Text(string='Notes')

    last_updated = fields.Datetime(string='Last Updated')
    import_source = fields.Char(string='Import Source')
    last_imported = fields.Datetime(string='Last Imported')
    import_notes = fields.Text(string='Import Notes')

    # ------------------------------------------------------------------
    # Phase 1: catalog / multi-vendor comparison
    # ------------------------------------------------------------------
    active = fields.Boolean(default=True)

    av_manufacturer_id = fields.Many2one(
        related='product_template_id.av_manufacturer_id', store=True,
        string='Manufacturer', index=True,
    )
    av_mpn = fields.Char(related='product_template_id.av_mpn', store=True, string='MPN')

    effective_cost = fields.Float(
        string='Effective Cost', digits='Product Price', aggregator='min',
        compute='_compute_effective_cost', store=True,
        help='Lowest positive cost from this vendor: Prompt Pay Cost when it is '
             'lower than Dealer Cost, otherwise Dealer Cost.',
    )
    margin_vs_msrp_pct = fields.Float(
        string='Margin vs MSRP %', compute='_compute_effective_cost', store=True,
        aggregator='avg', digits=(16, 1),
    )

    is_best_price = fields.Boolean(
        string='Best Price', compute='_compute_comparison', store=True,
        help='Lowest effective cost among this product\'s active vendor lines.',
    )
    is_preferred = fields.Boolean(
        string='Preferred', compute='_compute_comparison', store=True,
    )
    diff_vs_best = fields.Float(
        string='+ vs Best', digits='Product Price',
        compute='_compute_comparison', store=True, aggregator='max',
        help='How much more this vendor costs than the best price for the product.',
    )
    diff_vs_best_pct = fields.Float(
        string='+ vs Best %', digits=(16, 1),
        compute='_compute_comparison', store=True, aggregator='max',
    )

    qty_on_hand = fields.Integer(string='Vendor Qty On Hand')
    stock_status = fields.Selection(
        STOCK_STATUS_VALUES, string='Stock Status', default='unknown',
    )
    stock_checked_at = fields.Datetime(string='Stock Checked')

    moq = fields.Integer(string='Min Order Qty')
    vendor_url = fields.Char(string='Vendor Product URL')

    source_type = fields.Selection(SOURCE_TYPES, string='Price Source', default='manual')
    last_price_update = fields.Datetime(
        string='Last Price Update', index=True,
        help='When any price on this line last changed (set automatically).',
    )
    import_profile_id = fields.Many2one(
        'av.vendor.import.profile', string='Last Import Profile', ondelete='set null',
    )

    history_ids = fields.One2many('av.vendor.price.history', 'pricing_id', string='Price History')
    history_count = fields.Integer(compute='_compute_history_count')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends('dealer_cost', 'prompt_pay_cost', 'msrp')
    def _compute_effective_cost(self):
        for line in self:
            costs = [c for c in (line.dealer_cost, line.prompt_pay_cost) if c and c > 0]
            line.effective_cost = min(costs) if costs else 0.0
            if line.msrp and line.effective_cost:
                line.margin_vs_msrp_pct = (line.msrp - line.effective_cost) / line.msrp * 100.0
            else:
                line.margin_vs_msrp_pct = 0.0

    @api.depends(
        'effective_cost', 'active',
        'product_template_id.av_best_vendor_pricing_id',
        'product_template_id.av_best_cost',
        'product_template_id.av_preferred_vendor_pricing_id',
    )
    def _compute_comparison(self):
        for line in self:
            product = line.product_template_id
            best = product.av_best_cost
            line.is_best_price = bool(line.active and product.av_best_vendor_pricing_id
                                      and product.av_best_vendor_pricing_id.id == line.id)
            line.is_preferred = bool(product.av_preferred_vendor_pricing_id
                                     and product.av_preferred_vendor_pricing_id.id == line.id)
            if line.active and best and line.effective_cost:
                line.diff_vs_best = line.effective_cost - best
                line.diff_vs_best_pct = (line.effective_cost - best) / best * 100.0
            else:
                line.diff_vs_best = 0.0
                line.diff_vs_best_pct = 0.0

    def _compute_history_count(self):
        data = self.env['av.vendor.price.history']._read_group(
            [('pricing_id', 'in', self.ids)], ['pricing_id'], ['__count'])
        counts = {pricing.id: count for pricing, count in data}
        for line in self:
            line.history_count = counts.get(line.id, 0)

    # ------------------------------------------------------------------
    # Price history logging
    # ------------------------------------------------------------------
    def _av_history_context(self):
        ctx = self.env.context
        return {
            'source_type': ctx.get('av_price_source') or 'manual',
            'source_ref': ctx.get('av_price_source_ref') or False,
            'import_profile_id': ctx.get('av_import_profile_id') or False,
        }

    @api.model_create_multi
    def create(self, vals_list):
        now = fields.Datetime.now()
        source = self._av_history_context()
        for vals in vals_list:
            if any(vals.get(f) for f in PRICE_FIELDS):
                vals.setdefault('last_price_update', now)
            vals.setdefault('source_type', source['source_type'])
            if 'stock_status' in vals or 'qty_on_hand' in vals:
                vals.setdefault('stock_checked_at', now)
        records = super().create(vals_list)
        if not self.env.context.get('av_skip_price_history'):
            history_vals = []
            for rec in records:
                if any(rec[f] for f in PRICE_FIELDS):
                    history_vals.append(rec._av_history_vals({}, source, 'create'))
            if history_vals:
                self.env['av.vendor.price.history'].sudo().create(history_vals)
        return records

    def write(self, vals):
        price_keys = [f for f in PRICE_FIELDS if f in vals]
        before = {}
        if price_keys and not self.env.context.get('av_skip_price_history'):
            before = {rec.id: {f: rec[f] for f in PRICE_FIELDS} for rec in self}
        now = fields.Datetime.now()
        if 'stock_status' in vals or 'qty_on_hand' in vals:
            vals = dict(vals, stock_checked_at=vals.get('stock_checked_at') or now)
        result = super().write(vals)
        if before:
            source = self._av_history_context()
            history_vals = []
            changed = self.browse()
            for rec in self:
                old = before.get(rec.id, {})
                if any(round(old.get(f) or 0.0, 4) != round(rec[f] or 0.0, 4) for f in PRICE_FIELDS):
                    history_vals.append(rec._av_history_vals(old, source, 'update'))
                    changed |= rec
            if history_vals:
                self.env['av.vendor.price.history'].sudo().create(history_vals)
            if changed and 'last_price_update' not in vals:
                stamp = {'last_price_update': now}
                if self.env.context.get('av_price_source'):
                    stamp['source_type'] = source['source_type']
                super(AvVendorPricing, changed).write(stamp)
        return result

    def _av_history_vals(self, old, source, change_type):
        self.ensure_one()
        old_cost = old.get('dealer_cost') or 0.0
        vals = {
            'pricing_id': self.id,
            'change_type': change_type,
            'source_type': source['source_type'],
            'source_ref': source['source_ref'],
            'import_profile_id': source['import_profile_id'],
            'old_dealer_cost': old_cost,
            'old_prompt_pay_cost': old.get('prompt_pay_cost') or 0.0,
            'old_map_price': old.get('map_price') or 0.0,
            'old_msrp': old.get('msrp') or 0.0,
            'dealer_cost': self.dealer_cost,
            'prompt_pay_cost': self.prompt_pay_cost,
            'map_price': self.map_price,
            'msrp': self.msrp,
        }
        if old_cost and self.dealer_cost:
            vals['dealer_cost_change_pct'] = (self.dealer_cost - old_cost) / old_cost * 100.0
        return vals

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_set_preferred(self):
        for line in self:
            line.product_template_id.av_preferred_vendor_pricing_id = line.id
        return True

    def action_clear_preferred(self):
        for line in self:
            if line.product_template_id.av_preferred_vendor_pricing_id == line:
                line.product_template_id.av_preferred_vendor_pricing_id = False
        return True

    def action_open_history(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Price History: %s', self.display_name),
            'res_model': 'av.vendor.price.history',
            'view_mode': 'list,graph,pivot',
            'domain': [('pricing_id', '=', self.id)],
            'context': {'default_pricing_id': self.id},
        }

    def action_open_vendor_url(self):
        self.ensure_one()
        if not self.vendor_url:
            raise UserError(_('No vendor product URL on this line.'))
        return {'type': 'ir.actions.act_url', 'url': self.vendor_url, 'target': 'new'}

    @api.depends('vendor_id', 'vendor_sku')
    def _compute_display_name(self):
        for line in self:
            vendor = line.vendor_id.name or ''
            line.display_name = f'{vendor} / {line.vendor_sku}' if vendor else (line.vendor_sku or '')
