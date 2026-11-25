from odoo import models, fields, api, _
from odoo.exceptions import ValidationError

from ..tools.price_list_parser import mpn_key


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    _sql_constraints = [
        (
            'unique_av_manufacturer_mpn',
            'unique(av_manufacturer_id, av_mpn)',
            'This manufacturer part number already exists for this manufacturer.'
        ),
    ]

    av_manufacturer_id = fields.Many2one(
        'av.manufacturer',
        string='Manufacturer',
        ondelete='set null'
    )

    av_equipment_type_id = fields.Many2one(
        'av.equipment.type',
        string='Equipment Type',
        ondelete='set null'
    )

    av_mpn = fields.Char(string='Manufacturer Part Number')
    av_customer_descriptor = fields.Char(string='Customer Descriptor')
    av_short_description = fields.Text(string='Short Description')

    av_lifecycle_status = fields.Selection([
        ('active', 'Active'),
        ('deprecated', 'Deprecated'),
        ('discontinued', 'Discontinued'),
    ], string='Lifecycle Status', default='active')

    av_proposal_visible = fields.Boolean(string='Visible In Proposals', default=True)

    av_import_source = fields.Char(string='Import Source')
    av_last_imported = fields.Datetime(string='Last Imported')
    av_import_notes = fields.Text(string='Import Notes')

    av_datasheet_url = fields.Char(string='Datasheet URL')
    av_support_url = fields.Char(string='Support URL')

    av_rack_units = fields.Float(string='Rack Units (RU)')
    av_power_draw_watts = fields.Float(string='Power Draw (W)')

    av_width_in = fields.Float(string='Width (in)')
    av_width_cm = fields.Float(string='Width (cm)')
    av_height_in = fields.Float(string='Height (in)')
    av_height_cm = fields.Float(string='Height (cm)')
    av_depth_in = fields.Float(string='Depth (in)')
    av_depth_cm = fields.Float(string='Depth (cm)')
    av_weight_lb = fields.Float(string='Weight (lb)')
    av_weight_kg = fields.Float(string='Weight (kg)')

    av_networked = fields.Boolean(string='Networked Device')
    av_network_port_count = fields.Integer(string='Network Port Count')
    av_poe_powered = fields.Boolean(string='PoE Powered')
    av_poe_wattage = fields.Float(string='PoE Wattage')
    av_dante_enabled = fields.Boolean(string='Dante Enabled')
    av_ndi_enabled = fields.Boolean(string='NDI Enabled')

    av_redundant_psu = fields.Boolean(string='Redundant PSU')
    av_cooling_required = fields.Boolean(string='Forced Air Cooling')

    av_connector_line_ids = fields.One2many(
        'av.product.connector',
        'product_template_id',
        string='Connectors'
    )

    av_vendor_pricing_ids = fields.One2many(
        'av.vendor.pricing',
        'product_template_id',
        string='Vendor Pricing'
    )

    av_document_ids = fields.One2many(
        'av.product.document',
        'product_tmpl_id',
        string='Product Documents'
    )

    # ------------------------------------------------------------------
    # Phase 1: multi-vendor catalog
    # ------------------------------------------------------------------
    av_mpn_key = fields.Char(
        string='MPN Match Key', compute='_compute_av_mpn_key', store=True, index=True,
        help='Normalized MPN (upper-case, letters and digits only) used to de-duplicate '
             'products across vendor feeds.',
    )
    av_preferred_vendor_pricing_id = fields.Many2one(
        'av.vendor.pricing', string='Preferred Vendor Line',
        domain="[('product_template_id', '=', id)]", ondelete='set null',
        help='The vendor you normally buy this product from. Quoting cost uses this '
             'line first, then falls back to the best price.',
    )
    av_preferred_vendor_id = fields.Many2one(
        related='av_preferred_vendor_pricing_id.vendor_id', string='Preferred Vendor', store=True,
    )
    av_best_vendor_pricing_id = fields.Many2one(
        'av.vendor.pricing', string='Best Price Line',
        compute='_compute_av_vendor_summary', store=True,
    )
    av_best_vendor_id = fields.Many2one(
        'res.partner', string='Best Price Vendor',
        compute='_compute_av_vendor_summary', store=True,
    )
    av_best_cost = fields.Float(
        string='Best Cost', digits='Product Price',
        compute='_compute_av_vendor_summary', store=True,
    )
    av_best_in_stock_cost = fields.Float(
        string='Best In-Stock Cost', digits='Product Price',
        compute='_compute_av_vendor_summary', store=True,
    )
    av_best_in_stock_vendor_id = fields.Many2one(
        'res.partner', string='Best In-Stock Vendor',
        compute='_compute_av_vendor_summary', store=True,
    )
    av_highest_cost = fields.Float(
        string='Highest Cost', digits='Product Price',
        compute='_compute_av_vendor_summary', store=True,
    )
    av_price_spread = fields.Float(
        string='Price Spread', digits='Product Price',
        compute='_compute_av_vendor_summary', store=True,
        help='Highest minus lowest vendor cost: what picking the right vendor saves.',
    )
    av_vendor_count = fields.Integer(
        string='# Vendors', compute='_compute_av_vendor_summary', store=True,
    )
    av_in_stock_vendor_count = fields.Integer(
        string='# Vendors In Stock', compute='_compute_av_vendor_summary', store=True,
    )
    av_quote_cost = fields.Float(
        string='Quote Cost', digits='Product Price',
        compute='_compute_av_vendor_summary', store=True,
        help='Cost that quoting will use: preferred vendor line if set and priced, '
             'otherwise the best price.',
    )
    av_quote_cost_source = fields.Selection(
        [('preferred', 'Preferred Vendor'), ('best', 'Best Price'), ('none', 'No Vendor Pricing')],
        string='Quote Cost From', compute='_compute_av_vendor_summary', store=True,
    )
    av_msrp = fields.Float(
        string='MSRP (Vendor)', digits='Product Price',
        compute='_compute_av_vendor_summary', store=True,
        help='Highest MSRP reported by any vendor line.',
    )
    av_last_price_update = fields.Datetime(
        string='Last Price Update', compute='_compute_av_vendor_summary', store=True,
    )

    @api.depends('av_mpn')
    def _compute_av_mpn_key(self):
        for product in self:
            product.av_mpn_key = mpn_key(product.av_mpn) or False

    @api.depends(
        'av_vendor_pricing_ids.effective_cost',
        'av_vendor_pricing_ids.active',
        'av_vendor_pricing_ids.stock_status',
        'av_vendor_pricing_ids.msrp',
        'av_vendor_pricing_ids.last_price_update',
        'av_vendor_pricing_ids.vendor_id',
        'av_preferred_vendor_pricing_id',
        'av_preferred_vendor_pricing_id.effective_cost',
    )
    def _compute_av_vendor_summary(self):
        stock_rank = {'in_stock': 0, 'limited': 1, 'special_order': 2, 'unknown': 3,
                      'backorder': 4, 'out_of_stock': 5, 'discontinued': 6}
        for product in self:
            lines = product.av_vendor_pricing_ids.filtered('active')
            priced = lines.filtered(lambda l: l.effective_cost > 0)
            best = priced.sorted(
                key=lambda l: (l.effective_cost, stock_rank.get(l.stock_status or 'unknown', 3), l.id)
            )[:1]
            in_stock = priced.filtered(lambda l: l.stock_status in ('in_stock', 'limited'))
            best_in_stock = in_stock.sorted(key=lambda l: (l.effective_cost, l.id))[:1]
            costs = priced.mapped('effective_cost')

            product.av_best_vendor_pricing_id = best.id or False
            product.av_best_vendor_id = best.vendor_id.id or False
            product.av_best_cost = best.effective_cost if best else 0.0
            product.av_best_in_stock_cost = best_in_stock.effective_cost if best_in_stock else 0.0
            product.av_best_in_stock_vendor_id = best_in_stock.vendor_id.id or False
            product.av_highest_cost = max(costs) if costs else 0.0
            product.av_price_spread = (max(costs) - min(costs)) if costs else 0.0
            product.av_vendor_count = len(set(lines.mapped('vendor_id').ids))
            product.av_in_stock_vendor_count = len(set(in_stock.mapped('vendor_id').ids))
            product.av_msrp = max(lines.mapped('msrp') or [0.0])
            dates = [d for d in lines.mapped('last_price_update') if d]
            product.av_last_price_update = max(dates) if dates else False

            preferred = product.av_preferred_vendor_pricing_id
            if preferred and preferred.active and preferred.effective_cost > 0:
                product.av_quote_cost = preferred.effective_cost
                product.av_quote_cost_source = 'preferred'
            elif best:
                product.av_quote_cost = best.effective_cost
                product.av_quote_cost_source = 'best'
            else:
                product.av_quote_cost = 0.0
                product.av_quote_cost_source = 'none'

    @api.constrains('av_preferred_vendor_pricing_id')
    def _check_av_preferred_vendor_pricing(self):
        for product in self:
            line = product.av_preferred_vendor_pricing_id
            if line and line.product_template_id != product:
                raise ValidationError(_('The preferred vendor line must belong to this product.'))

    def action_av_use_best_as_preferred(self):
        for product in self:
            if product.av_best_vendor_pricing_id:
                product.av_preferred_vendor_pricing_id = product.av_best_vendor_pricing_id
        return True

    def action_av_apply_quote_cost(self):
        """Copy Quote Cost into Odoo's standard Cost field (explicit, never automatic)."""
        for product in self:
            if product.av_quote_cost > 0:
                product.standard_price = product.av_quote_cost
        return True

    def action_av_open_vendor_comparison(self):
        self.ensure_one()
        action = self.env.ref('av_products.action_av_vendor_comparison').read()[0]
        action['domain'] = [('product_template_id', '=', self.id)]
        action['context'] = {'default_product_template_id': self.id}
        return action

    def action_av_open_price_history(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Price History'),
            'res_model': 'av.vendor.price.history',
            'view_mode': 'list,graph,pivot',
            'domain': [('product_template_id', '=', self.id)],
        }

    @api.onchange('av_width_in')
    def _onchange_width_in(self):
        if self.av_width_in:
            self.av_width_cm = self.av_width_in * 2.54

    @api.onchange('av_width_cm')
    def _onchange_width_cm(self):
        if self.av_width_cm:
            self.av_width_in = self.av_width_cm / 2.54

    @api.onchange('av_height_in')
    def _onchange_height_in(self):
        if self.av_height_in:
            self.av_height_cm = self.av_height_in * 2.54

    @api.onchange('av_height_cm')
    def _onchange_height_cm(self):
        if self.av_height_cm:
            self.av_height_in = self.av_height_cm / 2.54

    @api.onchange('av_depth_in')
    def _onchange_depth_in(self):
        if self.av_depth_in:
            self.av_depth_cm = self.av_depth_in * 2.54

    @api.onchange('av_depth_cm')
    def _onchange_depth_cm(self):
        if self.av_depth_cm:
            self.av_depth_in = self.av_depth_cm / 2.54

    @api.onchange('av_weight_lb')
    def _onchange_weight_lb(self):
        if self.av_weight_lb:
            self.av_weight_kg = self.av_weight_lb * 0.45359237

    @api.onchange('av_weight_kg')
    def _onchange_weight_kg(self):
        if self.av_weight_kg:
            self.av_weight_lb = self.av_weight_kg / 0.45359237
