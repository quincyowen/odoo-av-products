# -*- coding: utf-8 -*-
"""v1.4 quote builder: Quote (sale.order) -> Rooms -> Lines, alternates, accessories, factor pricing."""
import json

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import float_round

from .av_quote_catalog import AV_GROUPS

LINE_KINDS = [
    ('equipment', 'Equipment'),
    ('accessory', 'Accessory'),
    ('labor', 'Labor (internal hours)'),
    ('custom', 'Custom Item'),
    ('factor_extras', 'Extras / Parts / Smalls'),
    ('factor_labor', 'Labor (fixed)'),
    ('factor_shipping', 'Shipping'),
    ('factor_custom', 'Other Factor'),
    ('labor_manual', 'Labor (manual hours)'),
    ('section', 'Room Heading'),
]
FACTOR_KINDS = ('factor_extras', 'factor_labor', 'factor_shipping', 'factor_custom')
EQUIPMENT_KINDS = ('equipment', 'accessory', 'custom')
FACTOR_BASES = [
    ('equipment', 'Major equipment'),
    ('equipment_extras', 'Equipment + extras'),
    ('all', 'Equipment + extras + labor'),
]
ROOM_PRESETS = ['Stage', 'Stage Rack', 'FOH', 'Sanctuary', 'Lobby', 'Kids Room', 'Conference Room',
                'Classroom', 'Booth', 'Network Rack']


class ResCompany(models.Model):
    _inherit = 'res.company'

    av_extras_pct = fields.Float(string='Extras / Parts / Smalls %', default=15.0,
                                 help='Percent of the major equipment subtotal.')
    av_labor_pct = fields.Float(string='Labor %', default=35.0, help='Percent of (equipment + extras).')
    av_shipping_pct = fields.Float(string='Shipping %', default=3.0, help='Percent of (equipment + extras), not labor.')
    av_price_basis = fields.Selection([('msrp', 'MSRP'), ('map', 'MAP'), ('markup', 'Cost + markup')],
                                      string='Default Sell Price', default='msrp',
                                      help='Sell price used when a product is added: MSRP (or MAP, or cost + '
                                           'markup when there is no MSRP/MAP).')
    av_markup_pct = fields.Float(string='Default Markup % on Cost', default=40.0)
    av_labor_rate = fields.Float(string='Manual Labor Rate / hr', default=95.0,
                                 help='Rate for quick manual labor lines ("0.1 hr setup").')
    av_factor_template_ids = fields.One2many('av.quote.factor.template', 'company_id', string='Other Factors',
                                             help='Extra factors added to every new quote (e.g. permits 1% of all).')
    av_room_presets = fields.Char(string='Room Presets', default=', '.join(ROOM_PRESETS),
                                  help='Comma separated room names offered as one-click chips in the builder.')


class AvQuoteRoom(models.Model):
    _name = 'av.quote.room'
    _description = 'Quote Room / Area'
    _order = 'sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    description = fields.Text()
    line_ids = fields.One2many('sale.order.line', 'av_room_id', string='Lines')
    subtotal = fields.Monetary(compute='_compute_subtotal', currency_field='currency_id')
    currency_id = fields.Many2one(related='order_id.currency_id')

    @api.depends('line_ids.price_subtotal', 'line_ids.av_kind')
    def _compute_subtotal(self):
        for room in self:
            room.subtotal = sum(room.line_ids.filtered(lambda l: l.av_kind != 'section').mapped('price_subtotal'))


class AvQuoteAlternate(models.Model):
    _name = 'av.quote.alternate'
    _description = 'Customer-selectable alternate for a quote line'
    _order = 'sequence, id'

    line_id = fields.Many2one('sale.order.line', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    product_tmpl_id = fields.Many2one('product.template', required=True, ondelete='restrict')
    vendor_pricing_id = fields.Many2one('av.vendor.pricing', ondelete='set null')
    name = fields.Text()
    cost = fields.Float(digits='Product Price')
    msrp = fields.Float(digits='Product Price')
    map_price = fields.Float(digits='Product Price')
    price_unit = fields.Float(digits='Product Price')
    discount = fields.Float()
    note = fields.Char()


class AvQuoteFactorTemplate(models.Model):
    _name = 'av.quote.factor.template'
    _description = 'Default extra factor for new quotes'
    _order = 'sequence, id'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    pct = fields.Float(string='%')
    base = fields.Selection(FACTOR_BASES, default='equipment', required=True)



class AvQuoteFactor(models.Model):
    _name = 'av.quote.factor'
    _description = 'Extra factor on a quote'
    _order = 'sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    pct = fields.Float(string='%')
    base = fields.Selection(FACTOR_BASES, default='equipment', required=True)

    @api.model_create_multi
    def create(self, vals_list):
        # a line that is fully out of factors (master unchecked) stays out when a new factor is added
        orders = self.env['sale.order'].browse({v.get('order_id') for v in vals_list if v.get('order_id')})
        off_lines = orders.order_line.filtered(lambda l: l.av_kind in EQUIPMENT_KINDS and l.av_factor_state == 'none')
        recs = super().create(vals_list)
        for f in recs:
            for l in off_lines.filtered(lambda l, f=f: l.order_id == f.order_id):
                l.av_fx_off_factor_ids = [(4, f.id)]
        return recs


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    av_is_quote = fields.Boolean(string='AV Quote', index=True)
    av_room_ids = fields.One2many('av.quote.room', 'order_id', string='Rooms')
    av_command_ids = fields.One2many('av.quote.command', 'order_id', string='Commands')
    av_factor_enabled = fields.Boolean(string='Factor Pricing', default=True)
    av_extras_pct = fields.Float(string='Extras %', default=lambda s: s.env.company.av_extras_pct)
    av_labor_pct = fields.Float(string='Labor %', default=lambda s: s.env.company.av_labor_pct)
    av_shipping_pct = fields.Float(string='Shipping %', default=lambda s: s.env.company.av_shipping_pct)
    av_equipment_subtotal = fields.Monetary(compute='_compute_av_totals', string='Major Equipment')
    av_extras_amount = fields.Monetary(compute='_compute_av_totals', string='Extras / Parts / Smalls')
    av_labor_amount = fields.Monetary(compute='_compute_av_totals', string='Labor')
    av_shipping_amount = fields.Monetary(compute='_compute_av_totals', string='Shipping')
    av_cost_total = fields.Monetary(compute='_compute_av_totals', string='Equipment Cost')
    av_margin = fields.Monetary(compute='_compute_av_totals', string='Equipment Margin')
    av_labor_hours = fields.Float(compute='_compute_av_totals', string='Internal Labor Hours')
    av_factor_ids = fields.One2many('av.quote.factor', 'order_id', string='Other Factors')
    av_excluded_subtotal = fields.Monetary(compute='_compute_av_totals', string='Excluded from Factors',
                                           help='Lines with "Include in factors" unchecked: sold at their own price, '
                                                'not part of the extras / labor / shipping base.')
    av_manual_labor_amount = fields.Monetary(compute='_compute_av_totals', string='Manual Labor')
    av_other_factor_amount = fields.Monetary(compute='_compute_av_totals', string='Other Factors Total')

    @api.depends('order_line.price_subtotal', 'order_line.av_kind', 'order_line.av_cost',
                 'order_line.product_uom_qty', 'order_line.av_hours', 'order_line.av_include_factors',
                 'order_line.av_fx_extras', 'order_line.av_fx_labor', 'order_line.av_fx_shipping',
                 'order_line.av_fx_off_factor_ids',
                 'av_extras_pct', 'av_labor_pct', 'av_shipping_pct', 'av_factor_enabled')
    def _compute_av_totals(self):
        for so in self:
            lines = so.order_line.filtered(lambda l: not l.display_type)
            equip = lines.filtered(lambda l: l.av_kind in EQUIPMENT_KINDS)
            so.av_equipment_subtotal = sum(equip.filtered(lambda l: l.av_factor_state != 'none').mapped('price_subtotal'))
            so.av_excluded_subtotal = sum(equip.filtered(lambda l: l.av_factor_state == 'none').mapped('price_subtotal'))
            so.av_manual_labor_amount = sum(lines.filtered(lambda l: l.av_kind == 'labor_manual').mapped('price_subtotal'))
            so.av_other_factor_amount = sum(lines.filtered(lambda l: l.av_kind == 'factor_custom').mapped('price_subtotal'))
            so.av_extras_amount = sum(lines.filtered(lambda l: l.av_kind == 'factor_extras').mapped('price_subtotal'))
            so.av_labor_amount = sum(lines.filtered(lambda l: l.av_kind == 'factor_labor').mapped('price_subtotal')) \
                + sum(lines.filtered(lambda l: l.av_kind == 'labor').mapped('price_subtotal'))
            so.av_shipping_amount = sum(lines.filtered(lambda l: l.av_kind == 'factor_shipping').mapped('price_subtotal'))
            so.av_cost_total = sum(l.av_cost * l.product_uom_qty for l in equip)
            so.av_margin = so.av_equipment_subtotal + so.av_excluded_subtotal - so.av_cost_total
            so.av_labor_hours = sum(l.av_hours * l.product_uom_qty for l in lines.filtered(lambda l: l.av_kind == 'labor')) \
                + sum(lines.filtered(lambda l: l.av_kind == 'labor_manual').mapped('product_uom_qty'))

    # ------------------------------------------------------------------ factor math
    def _av_factor_breakdown(self):
        """Judson's method with per-line factor chips (v1.7). Each equipment line has chips
        E (extras), L (labor), S (shipping) and one per custom factor, all on by default.
             extras   = E% x equipment on E-on lines
             labor    = L% x (equipment on L-on lines + extras attributable to them)
             shipping = S% x (equipment on S-on lines + extras attributable to them)   -- never labor
             other    = X% x its base on X-on lines (equipment / + extras / + extras + labor)
        "Extras attributable" to a set of lines = E% x the equipment of those lines whose E chip is
        on. With every chip on this is exactly 15% EQ / 35% (EQ + E) / 3% (EQ + E)."""
        self.ensure_one()
        cur = self.currency_id
        lines = self.order_line.filtered(lambda l: not l.display_type and l.av_kind in EQUIPMENT_KINDS)
        e, lp, sp = self.av_extras_pct / 100.0, self.av_labor_pct / 100.0, self.av_shipping_pct / 100.0
        sub = lambda ls: sum(ls.mapped('price_subtotal'))
        none = lines.filtered(lambda l: l.av_factor_state == 'none')
        some = lines.filtered(lambda l: l.av_factor_state == 'some')
        res = {'equipment': cur.round(sub(lines - none)), 'excluded': cur.round(sub(none)),
               'excluded_count': len(none), 'partial': cur.round(sub(some)), 'partial_count': len(some),
               'extras': 0.0, 'labor': 0.0, 'shipping': 0.0, 'other': [], 'bases': {}}
        on_e = lines.filtered('av_fx_extras')

        def with_extras(sel):
            return sub(sel) + cur.round(sub(sel & on_e) * e)

        def labor_of(sel):
            return cur.round(with_extras(sel & lines.filtered('av_fx_labor')) * lp)

        res['bases'] = {'extras': cur.round(sub(on_e)),
                        'labor': cur.round(with_extras(lines.filtered('av_fx_labor'))),
                        'shipping': cur.round(with_extras(lines.filtered('av_fx_shipping')))}
        if not self.av_factor_enabled:
            res['other'] = [{'factor': f, 'amount': 0.0, 'base': 0.0} for f in self.av_factor_ids]
            return res
        res['extras'] = cur.round(res['bases']['extras'] * e)
        res['labor'] = cur.round(res['bases']['labor'] * lp)
        res['shipping'] = cur.round(res['bases']['shipping'] * sp)
        for f in self.av_factor_ids.sorted(lambda f: (f.sequence, f.id)):
            sel = lines.filtered(lambda l, f=f: f not in l.av_fx_off_factor_ids)
            base = sub(sel) if f.base == 'equipment' else with_extras(sel) if f.base == 'equipment_extras' \
                else with_extras(sel) + labor_of(sel)
            res['other'].append({'factor': f, 'amount': cur.round(base * f.pct / 100.0), 'base': cur.round(base)})
        return res

    def _av_factor_multiplier(self, line=None):
        """Total-price multiplier for $1 of equipment on a line (all chips on when no line is given)."""
        self.ensure_one()
        if not self.av_factor_enabled:
            return 1.0
        e, lp, sp = self.av_extras_pct / 100.0, self.av_labor_pct / 100.0, self.av_shipping_pct / 100.0
        E = line.av_fx_extras if line else True
        L = line.av_fx_labor if line else True
        S = line.av_fx_shipping if line else True
        we = 1 + (e if E else 0)
        m = we + (lp * we if L else 0) + (sp * we if S else 0)
        for f in self.av_factor_ids:
            if line and f in line.av_fx_off_factor_ids:
                continue
            base = {'equipment': 1.0, 'equipment_extras': we, 'all': we + (lp * we if L else 0)}[f.base]
            m += base * f.pct / 100.0
        return m

    def _av_factor_amounts(self):
        b = self._av_factor_breakdown()
        return b['equipment'], b['extras'], b['labor'], b['shipping']

    def _av_recompute_factors(self):
        Line = self.env['sale.order.line']
        refs = {
            'factor_extras': 'av_products.product_av_factor_extras',
            'factor_labor': 'av_products.product_av_factor_labor',
            'factor_shipping': 'av_products.product_av_factor_shipping',
        }
        base_label = dict(FACTOR_BASES)
        for so in self:
            if not so.av_is_quote or so.state not in ('draft', 'sent'):
                continue
            b = so._av_factor_breakdown()
            wanted = [
                ('factor_extras', False, b['extras'],
                 _('Extras, parts & smalls (%s%% of equipment)', _fmt_pct(so.av_extras_pct))),
                ('factor_labor', False, b['labor'],
                 _('Installation labor, fixed price (%s%% of equipment + extras)', _fmt_pct(so.av_labor_pct))),
                ('factor_shipping', False, b['shipping'],
                 _('Shipping & freight (%s%% of equipment + extras)', _fmt_pct(so.av_shipping_pct))),
            ] + [('factor_custom', o['factor'], o['amount'],
                  _('%(name)s (%(pct)s%% of %(base)s)', name=o['factor'].name, pct=_fmt_pct(o['factor'].pct),
                    base=base_label[o['factor'].base].lower())) for o in b['other']]
            keep = Line
            for i, (kind, factor, amount, label) in enumerate(wanted):
                line = so.order_line.filtered(lambda l: l.av_kind == kind and l.av_factor_id == factor)[:1]
                if not so.av_factor_enabled or not amount:
                    continue
                vals = {'price_unit': amount, 'product_uom_qty': 1, 'name': label, 'discount': 0.0,
                        'sequence': 900000 + i}
                if line:
                    if line.price_unit != amount or line.name != label or line.sequence != 900000 + i:
                        line.write(vals)
                else:
                    product = self.env.ref(refs.get(kind, 'av_products.product_av_factor_other'))
                    line = Line.create(dict(vals, order_id=so.id, product_id=product.id, av_kind=kind,
                                            av_factor_id=factor.id if factor else False))
                    line.write({'price_unit': amount})
                keep |= line
            (so.order_line.filtered(lambda l: l.av_kind in FACTOR_KINDS) - keep).unlink()

    def _av_init_factors(self):
        for so in self:
            if so.av_factor_ids:
                continue
            for t in so.company_id.av_factor_template_ids:
                self.env['av.quote.factor'].create({'order_id': so.id, 'name': t.name, 'pct': t.pct,
                                                    'base': t.base, 'sequence': t.sequence})

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders.filtered('av_is_quote')._av_init_factors()
        return orders

    def copy(self, default=None):
        """Duplicating a quote keeps its own custom factors and each line's chips for them."""
        new_orders = super().copy(default)
        for old, new in zip(self, new_orders):
            if not (old.av_is_quote and new.av_is_quote):
                continue
            ctx = new.with_context(av_in_builder=True, mail_notrack=True)
            ctx.av_factor_ids.unlink()
            fmap = {f: f.copy({'order_id': new.id}) for f in old.av_factor_ids}
            olds = old.order_line.sorted(lambda l: (l.sequence, l.id))
            news = new.order_line.sorted(lambda l: (l.sequence, l.id))
            if len(olds) == len(news):
                for ol, nl in zip(olds, news):
                    if ol.av_fx_off_factor_ids:
                        nl.av_fx_off_factor_ids = [(6, 0, [fmap[f].id for f in ol.av_fx_off_factor_ids if f in fmap])]
            new._av_recompute_factors()
        return new_orders

    _AV_FACTOR_TRIGGERS = {'av_extras_pct', 'av_labor_pct', 'av_shipping_pct', 'av_factor_enabled', 'av_factor_ids',
                           'order_line'}

    def write(self, vals):
        res = super().write(vals)
        # edits made on the regular form (AV Quote tab / order lines) keep the factor lines in step
        if self._AV_FACTOR_TRIGGERS & set(vals) and not self.env.context.get('av_in_builder'):
            self.filtered('av_is_quote')._av_recompute_factors()
        return res

    def _av_resequence(self):
        """Rooms in order, each with a heading line and its lines (accessories right under their parent),
        so the standard quotation PDF / portal / invoices read room by room."""
        for so in self:
            seq = 10
            Line = self.env['sale.order.line']
            for room in so.av_room_ids.sorted(lambda r: (r.sequence, r.id)):
                heading = room.line_ids.filtered(lambda l: l.av_kind == 'section')[:1]
                if not heading:
                    heading = Line.create({'order_id': so.id, 'display_type': 'line_section', 'name': room.name,
                                           'av_room_id': room.id, 'av_kind': 'section', 'product_uom_qty': 0})
                if heading.name != room.name:
                    heading.name = room.name
                heading.sequence = seq
                seq += 1
                parents = room.line_ids.filtered(lambda l: l.av_kind != 'section' and not l.av_parent_line_id)
                for line in parents.sorted(lambda l: (l.av_sort, l.id)):
                    line.sequence = seq
                    seq += 1
                    for child in line.av_child_line_ids.sorted(lambda l: (l.av_sort, l.id)):
                        child.write({'sequence': seq, 'av_room_id': room.id})
                        seq += 1
            orphans = so.order_line.filtered(lambda l: not l.av_room_id and l.av_kind not in FACTOR_KINDS
                                             and not l.display_type)
            loose_head = so.order_line.filtered(lambda l: l.av_kind == 'section' and l.av_unassigned_heading)
            if orphans and so.av_room_ids and not loose_head:
                loose_head = Line.create({'order_id': so.id, 'display_type': 'line_section', 'av_kind': 'section',
                                          'av_unassigned_heading': True, 'name': _('General / Unassigned'),
                                          'product_uom_qty': 0})
            elif loose_head and not (orphans and so.av_room_ids):
                loose_head.unlink()
                loose_head = Line
            if loose_head:
                loose_head[1:].unlink()
                loose_head[:1].sequence = seq
                seq += 1
            # unassigned lines: main lines in order, each followed by its accessories
            for line in orphans.filtered(lambda l: not l.av_parent_line_id or l.av_parent_line_id.av_room_id) \
                    .sorted(lambda l: (l.av_sort, l.id)):
                line.sequence = seq
                seq += 1
                for child in (line.av_child_line_ids & orphans).sorted(lambda l: (l.av_sort, l.id)):
                    child.sequence = seq
                    seq += 1
            services = so.order_line.filtered(lambda l: l.av_kind in FACTOR_KINDS)
            heading = so.order_line.filtered(lambda l: l.display_type == 'line_section' and l.av_kind == 'section'
                                             and not l.av_room_id and not l.av_unassigned_heading)[:1]
            if services and not heading:
                heading = Line.create({'order_id': so.id, 'display_type': 'line_section', 'av_kind': 'section',
                                       'name': _('Project Services'), 'product_uom_qty': 0})
            elif not services and heading:
                heading.unlink()
                heading = Line
            if heading:
                heading.sequence = 899999
            for room_heading in so.order_line.filtered(lambda l: l.av_kind == 'section' and l.av_room_id
                                                       and l.av_room_id not in so.av_room_ids):
                room_heading.unlink()

    def _av_touch(self):
        self._av_recompute_factors()
        self._av_resequence()

    # ------------------------------------------------------------------ actions
    def action_av_open_builder(self):
        self.ensure_one()
        if not self.av_is_quote:
            self.av_is_quote = True
            self._av_init_factors()
        return {
            'type': 'ir.actions.client',
            'tag': 'av_quote_builder',
            'name': _('Quote Builder'),
            'context': {'active_id': self.id},
            'params': {'order_id': self.id},
        }

    @api.model
    def av_builder_new(self, partner_id=False, partner_name=False, title=False):
        """Create a quote from the builder's start screen (customer can be created inline)."""
        if not partner_id and partner_name:
            partner_id = self.env['res.partner'].create({'name': partner_name, 'customer_rank': 1}).id
        if not partner_id:
            raise UserError(_('Pick or type a customer.'))
        so = self.create({'partner_id': partner_id, 'av_is_quote': True, 'client_order_ref': title or False})
        return so.id

    # ------------------------------------------------------------------ builder API
    def av_builder_data(self):
        self.ensure_one()
        so = self
        cur = so.currency_id
        lines = so.order_line.filtered(lambda l: not l.display_type and l.av_kind not in FACTOR_KINDS)
        mult = so._av_factor_multiplier()

        def line_dict(l):
            p = l.product_id.product_tmpl_id
            vendors = [{'id': v.id, 'vendor': v.vendor_id.name or '?', 'cost': v.effective_cost, 'msrp': v.msrp,
                        'map': v.map_price, 'sku': v.vendor_sku, 'stock': v.stock_status or '',
                        'preferred': v == p.av_preferred_vendor_pricing_id, 'best': v == p.av_best_vendor_pricing_id}
                       for v in p.av_vendor_pricing_ids.filtered('active').sorted('effective_cost')]
            group = p.av_group or 'other'
            if group == 'other' and l.av_parent_line_id:
                group = l.av_parent_line_id.product_id.product_tmpl_id.av_group or 'other'
            manual = l.av_kind == 'labor_manual'
            return {
                'id': l.id,
                'room_id': l.av_room_id.id or False,
                'parent_id': l.av_parent_line_id.id or False,
                'kind': l.av_kind or 'equipment',
                'product_tmpl_id': p.id,
                'name': l.name if manual else p.name,
                'description': l.name,
                'brand': '' if manual else (p.av_manufacturer_id.name or ''),
                'mpn': '' if manual else (p.av_mpn or p.default_code or ''),
                'type': p.av_equipment_type_id.name or '',
                'group': group,
                'qty': l.product_uom_qty,
                'cost': l.av_cost,
                'msrp': l.av_msrp,
                'map': l.av_map,
                'price_unit': l.price_unit,
                'discount': l.discount,
                'discount_mode': l.av_discount_mode or 'pct',
                'discount_amount': l.av_discount_amount,
                'subtotal': l.price_subtotal,
                'margin_pct': ((l.price_subtotal - l.av_cost * l.product_uom_qty) / l.price_subtotal * 100.0)
                if l.price_subtotal else 0.0,
                'hours': l.av_hours,
                'include_factors': l.av_include_factors,
                'factor_state': l.av_factor_state,
                'fx': {'extras': l.av_fx_extras, 'labor': l.av_fx_labor, 'shipping': l.av_fx_shipping},
                'fx_off_ids': l.av_fx_off_factor_ids.ids,
                'vendor_pricing_id': l.av_vendor_pricing_id.id or False,
                'vendor': l.av_vendor_pricing_id.vendor_id.name or '',
                'vendors': vendors,
                'below_map': bool(l.av_map and l.price_unit * (1 - l.discount / 100.0) < l.av_map - 0.005),
                'alternates': [{
                    'id': a.id, 'product_tmpl_id': a.product_tmpl_id.id, 'name': a.product_tmpl_id.name,
                    'brand': a.product_tmpl_id.av_manufacturer_id.name or '', 'mpn': a.product_tmpl_id.av_mpn or '',
                    'price_unit': a.price_unit, 'cost': a.cost, 'msrp': a.msrp, 'map': a.map_price,
                    'vendor': a.vendor_pricing_id.vendor_id.name or '',
                    'delta': cur.round((a.price_unit * (1 - (a.discount or 0) / 100.0) - l.price_unit * (1 - l.discount / 100.0))
                                       * l.product_uom_qty),
                    # what the customer's total really moves by: factors ride on it only if the line is included
                    'delta_total': cur.round((a.price_unit * (1 - (a.discount or 0) / 100.0) - l.price_unit * (1 - l.discount / 100.0))
                                             * l.product_uom_qty * (so._av_factor_multiplier(l) if l.av_kind in EQUIPMENT_KINDS else 1.0)),
                } for a in l.av_alternate_ids],
                'sort': l.sequence,
            }

        rooms = []
        for room in so.av_room_ids.sorted(lambda r: (r.sequence, r.id)):
            rooms.append({'id': room.id, 'name': room.name, 'description': room.description or '',
                          'subtotal': room.subtotal, 'count': len(room.line_ids.filtered(lambda l: l.av_kind != 'section'))})
        groups = []
        group_names = dict(AV_GROUPS)
        data_lines = [line_dict(l) for l in lines.sorted(lambda l: (l.sequence, l.id))]
        for key, label in AV_GROUPS:
            gl = [d for d in data_lines if d['group'] == key and d['kind'] not in ('labor', 'labor_manual')]
            if gl:
                groups.append({'key': key, 'name': label, 'subtotal': sum(d['subtotal'] for d in gl)})
        labor_lines = [d for d in data_lines if d['kind'] in ('labor', 'labor_manual')]
        if labor_lines:
            groups.append({'key': 'labor', 'name': _('Labor items'), 'subtotal': sum(d['subtotal'] for d in labor_lines)})
        b = so._av_factor_breakdown()
        equip, extras, labor, shipping = b['equipment'], b['extras'], b['labor'], b['shipping']
        base_label = dict(FACTOR_BASES)
        cmds = so.av_command_ids.sorted('id', reverse=True)[:5]
        presets = [p.strip() for p in (so.company_id.av_room_presets or '').split(',') if p.strip()]
        return {
            'id': so.id,
            'name': so.name,
            'title': so.client_order_ref or '',
            'state': so.state,
            'editable': so.state in ('draft', 'sent'),
            'partner': {'id': so.partner_id.id, 'name': so.partner_id.display_name},
            'currency': {'symbol': cur.symbol, 'position': cur.position, 'digits': cur.decimal_places},
            'rooms': rooms,
            'pdf': {'price_style': so.av_pdf_price_style or 'lines', 'grouping': so.av_pdf_grouping or 'room'},
            'lines': data_lines,
            'groups': groups,
            'group_names': group_names,
            'room_presets': [p for p in presets if p.lower() not in {r['name'].lower() for r in rooms}],
            'factors': {'enabled': so.av_factor_enabled, 'extras_pct': so.av_extras_pct,
                        'labor_pct': so.av_labor_pct, 'shipping_pct': so.av_shipping_pct,
                        'labor_rate': so.company_id.av_labor_rate,
                        'bases': [{'key': k, 'name': v} for k, v in FACTOR_BASES],
                        'other': [{'id': o['factor'].id, 'name': o['factor'].name, 'pct': o['factor'].pct,
                                   'base': o['factor'].base, 'base_name': base_label[o['factor'].base],
                                   'amount': o['amount']} for o in b['other']],
                        'defaults': {'extras_pct': so.company_id.av_extras_pct, 'labor_pct': so.company_id.av_labor_pct,
                                     'shipping_pct': so.company_id.av_shipping_pct}},
            'totals': {
                'equipment': equip, 'extras': extras, 'labor': labor, 'shipping': shipping,
                'labor_items': sum(d['subtotal'] for d in labor_lines if d['kind'] == 'labor'),
                'manual_labor': so.av_manual_labor_amount,
                'excluded': b['excluded'],
                'excluded_count': b['excluded_count'],
                'partial': b['partial'], 'partial_count': b['partial_count'],
                'bases': b['bases'],
                'other_factors': sum(o['amount'] for o in b['other']),
                'multiplier': mult,
                'untaxed': so.amount_untaxed, 'tax': so.amount_tax, 'total': so.amount_total,
                'cost': so.av_cost_total, 'margin': so.av_margin,
                'margin_pct': (so.av_margin / (equip + b['excluded']) * 100.0) if (equip + b['excluded']) else 0.0,
                'hours': so.av_labor_hours,
                'effective_rate': ((labor + so.av_manual_labor_amount) / so.av_labor_hours) if so.av_labor_hours else 0.0,
            },
            'commands': [c._builder_dict() for c in cmds],
        }

    def av_builder_call(self, op, payload=None):
        """Single entry point for the OWL builder. Returns fresh builder data (plus 'result')."""
        self.ensure_one()
        payload = payload or {}
        # Builder edits are many tiny steps: don't flood the chatter with amount tracking.
        so = self.with_context(mail_notrack=True, av_in_builder=True)
        handler = getattr(so, '_avop_' + op, None)
        if not handler or op.startswith('_'):
            raise UserError(_('Unknown builder operation: %s', op))
        if op not in ('set_partner', 'set_title', 'refresh', 'set_pdf') and self.state not in ('draft', 'sent'):
            raise UserError(_('This quote is confirmed; make changes on a new revision.'))
        result = handler(**payload)
        so._av_touch()
        data = self.av_builder_data()
        data['result'] = result
        return data

    # --- rooms
    def _avop_add_room(self, name, after_id=False):
        name = (name or '').strip() or _('New Room')
        rooms = self.av_room_ids.sorted(lambda r: (r.sequence, r.id))
        seq = (rooms[-1].sequence + 10) if rooms else 10
        room = self.env['av.quote.room'].create({'order_id': self.id, 'name': name, 'sequence': seq})
        return {'room_id': room.id}

    def _av_room_by_name(self, name, create=True):
        name = (name or '').strip()
        if not name:
            return self.env['av.quote.room']
        low = name.lower()
        for room in self.av_room_ids:
            if room.name.lower() == low:
                return room
        norm = lambda s: ' '.join(w for w in s.lower().replace('room', ' ').split())
        for room in self.av_room_ids:
            if norm(room.name) == norm(name):
                return room
        q = norm(name)
        partial = self.av_room_ids.filtered(
            lambda r: len(q) >= 3 and (' %s ' % q) in (' %s ' % norm(r.name)))
        if len(partial) == 1:
            return partial
        if not create:
            return self.env['av.quote.room']
        nice = name if any(c.isupper() for c in name) else name.title()
        return self.env['av.quote.room'].browse(self._avop_add_room(nice)['room_id'])

    def _avop_rename_room(self, room_id, name):
        self._room(room_id).name = (name or '').strip() or _('Room')

    def _avop_delete_room(self, room_id):
        room = self._room(room_id)
        room.line_ids.unlink()
        room.unlink()

    def _avop_duplicate_room(self, room_id):
        room = self._room(room_id)
        new = room.copy({'order_id': self.id, 'name': _('%s (copy)', room.name), 'sequence': room.sequence + 1})
        mapping = {}
        for line in room.line_ids.filtered(lambda l: l.av_kind != 'section').sorted('sequence'):
            vals = {'av_room_id': new.id, 'order_id': self.id}
            if line.av_parent_line_id:
                vals['av_parent_line_id'] = mapping.get(line.av_parent_line_id.id, False)
            nl = line.copy(vals)
            nl.write({'price_unit': line.price_unit, 'discount': line.discount})
            for alt in line.av_alternate_ids:
                alt.copy({'line_id': nl.id})
            mapping[line.id] = nl.id
        self._avop_reorder_rooms([r.id for r in self.av_room_ids.sorted(lambda r: (r.sequence, r.id))])
        return {'room_id': new.id}

    def _avop_reorder_rooms(self, room_ids):
        for i, rid in enumerate(room_ids):
            self._room(rid).sequence = (i + 1) * 10

    def _room(self, room_id):
        room = self.av_room_ids.filtered(lambda r: r.id == int(room_id))
        if not room:
            raise UserError(_('That room is not on this quote.'))
        return room

    def _line(self, line_id):
        line = self.order_line.filtered(lambda l: l.id == int(line_id))
        if not line:
            raise UserError(_('That line is not on this quote any more.'))
        return line

    # --- lines
    def _av_default_price(self, cost, msrp, map_price, product):
        basis = self.company_id.av_price_basis or 'msrp'
        markup = cost * (1 + (self.company_id.av_markup_pct or 0) / 100.0) if cost else 0.0
        if basis == 'msrp':
            price = msrp or map_price or markup
        elif basis == 'map':
            price = map_price or msrp or markup
        else:
            price = markup or msrp or map_price
        return price or product.list_price

    def _avop_add_product(self, product_tmpl_id, room_id=False, qty=1, parent_id=False, vendor_pricing_id=False,
                          price_unit=None, discount=None, discount_mode='pct', discount_amount=0.0, kind=None,
                          room_name=False, system_id=False, system_name=False, unassigned=False):
        tmpl = self.env['product.template'].browse(int(product_tmpl_id)).exists()
        if not tmpl:
            raise UserError(_('Product not found.'))
        parent = self._line(parent_id) if parent_id else self.env['sale.order.line']
        if system_id:
            system = self._system(system_id)
        elif system_name:
            system = self._av_system_by_name(system_name)
        else:
            system = self._av_guess_system(tmpl, parent)
        if parent:
            room = parent.av_room_id
        elif room_id:
            room = self._room(room_id)
        elif room_name:
            room = self._av_room_by_name(room_name)
        elif unassigned or system_id or system_name:
            room = self.env['av.quote.room']  # v1.9: built by system, room picked later ("Unassigned")
        else:
            room = self.av_room_ids.sorted(lambda r: (r.sequence, r.id))[-1:] or \
                self.env['av.quote.room'].browse(self._avop_add_room(_('Main Room'))['room_id'])
        pricing = self.env['av.vendor.pricing'].browse(int(vendor_pricing_id)) if vendor_pricing_id else tmpl._av_default_pricing()
        if kind is None:
            kind = 'labor' if tmpl.type == 'service' else ('accessory' if parent else 'equipment')
        cost = pricing.effective_cost if pricing else (tmpl.av_quote_cost or tmpl.standard_price)
        msrp = (pricing.msrp if pricing else 0.0) or tmpl.av_msrp
        map_price = pricing.map_price if pricing else 0.0
        if price_unit is None:
            if kind == 'labor':
                price_unit = 0.0 if self.av_factor_enabled else tmpl.list_price * (tmpl.av_labor_hours or 1)
            else:
                price_unit = self._av_default_price(cost, msrp, map_price, tmpl)
        siblings = self._av_room_pool(room).filtered(lambda l: l.av_parent_line_id == parent and l.av_kind != 'section')
        sort = max(siblings.mapped('av_sort') or [0]) + 10
        ssort = max((system.line_ids if system else self.order_line.filtered(lambda l: not l.av_system_id))
                    .mapped('av_sys_sort') or [0]) + 10
        line = self.env['sale.order.line'].create({
            'order_id': self.id,
            'product_id': tmpl.product_variant_id.id,
            'product_uom_qty': qty or 1,
            'av_room_id': room.id or False,
            'av_system_id': system.id or False,
            'av_sys_sort': ssort,
            'av_parent_line_id': parent.id or False,
            'av_kind': kind,
            'av_vendor_pricing_id': pricing.id or False,
            'av_cost': cost,
            'av_msrp': msrp,
            'av_map': map_price,
            'av_hours': tmpl.av_labor_hours if kind == 'labor' else 0.0,
            'av_sort': sort,
        })
        line.write({'price_unit': price_unit})
        line._av_set_discount(discount_mode, discount if discount_mode == 'pct' else discount_amount)
        return {'line_id': line.id, 'room_id': room.id or False, 'system_id': system.id or False,
                'recommendations': [] if parent else tmpl.av_recommendations(
                    exclude_ids=self.order_line.mapped('product_id.product_tmpl_id').ids)}

    def _avop_update_line(self, line_id, **vals):
        line = self._line(line_id)
        write = {}
        if 'qty' in vals:
            write['product_uom_qty'] = max(0.0, float(vals['qty'] or 0))
        if 'price_unit' in vals:
            write['price_unit'] = float(vals['price_unit'] or 0)
        if 'description' in vals:
            write['name'] = vals['description'] or line.product_id.display_name
        if 'hours' in vals:
            write['av_hours'] = float(vals['hours'] or 0)
        if 'include_factors' in vals:
            write['av_include_factors'] = bool(vals['include_factors'])  # master: sets every chip
        for key in ('extras', 'labor', 'shipping'):
            if key in vals.get('fx', {}):
                write['av_fx_' + key] = bool(vals['fx'][key])
        for fid, on in (vals.get('fx_factors') or {}).items():
            f = self.av_factor_ids.filtered(lambda x: x.id == int(fid))
            if f:
                write.setdefault('av_fx_off_factor_ids', []).append((3 if on else 4, f.id))
        if 'vendor_pricing_id' in vals:
            pricing = self.env['av.vendor.pricing'].browse(int(vals['vendor_pricing_id']))
            if pricing.product_template_id != line.product_id.product_tmpl_id:
                raise UserError(_('That supplier line belongs to another product.'))
            write.update(av_vendor_pricing_id=pricing.id, av_cost=pricing.effective_cost,
                         av_msrp=pricing.msrp or line.av_msrp, av_map=pricing.map_price)
        keep_price = line.price_unit
        if write:
            line.write(write)
        if 'price_unit' not in write and line.price_unit != keep_price:
            line.price_unit = keep_price
        if 'discount_mode' in vals or 'discount_value' in vals:
            line._av_set_discount(vals.get('discount_mode') or line.av_discount_mode or 'pct',
                                  float(vals.get('discount_value') or 0))
        elif line.av_discount_mode == 'amount':
            line._av_set_discount('amount', line.av_discount_amount)
        if 'qty' in vals:
            for child in line.av_child_line_ids.filtered(lambda c: c.av_qty_ratio):
                child.product_uom_qty = child.av_qty_ratio * line.product_uom_qty

    def _avop_delete_line(self, line_id):
        line = self._line(line_id)
        (line | line.av_child_line_ids).unlink()

    def _avop_reorder_lines(self, room_id, line_ids, parent_id=False):
        """line_ids = new order of the parent lines (or of the accessories of parent_id) in room_id.
        A line dragged in from another room moves there with its accessories."""
        room = self._room(room_id) if room_id else self.env['av.quote.room']  # False = Unassigned
        for i, lid in enumerate(line_ids):
            line = self._line(lid)
            vals = {'av_sort': (i + 1) * 10}
            if not parent_id:
                if line.av_room_id != room:
                    vals['av_room_id'] = room.id or False
                    line.av_child_line_ids.write({'av_room_id': room.id or False})
                if line.av_parent_line_id:
                    vals['av_parent_line_id'] = False
                    if line.av_kind == 'accessory':
                        vals['av_kind'] = 'equipment'
            line.write(vals)

    def _avop_attach_line(self, line_id, parent_id):
        line, parent = self._line(line_id), self._line(parent_id)
        if line == parent or parent.av_parent_line_id:
            raise UserError(_('Accessories attach to a main line.'))
        line.av_child_line_ids.write({'av_parent_line_id': parent.id})
        line.av_child_line_ids.write({'av_system_id': parent.av_system_id.id or False})
        line.write({'av_parent_line_id': parent.id, 'av_room_id': parent.av_room_id.id or False,
                    'av_system_id': parent.av_system_id.id or False,
                    'av_kind': 'accessory' if line.av_kind == 'equipment' else line.av_kind,
                    'av_sort': max(parent.av_child_line_ids.mapped('av_sort') or [0]) + 10})

    def _avop_move_line(self, line_id, room_id):
        line = self._line(line_id)
        room = self._room(room_id) if room_id else self.env['av.quote.room']  # False = Unassigned
        sort = max(self._av_room_pool(room).mapped('av_sort') or [0]) + 10
        (line | line.av_child_line_ids).write({'av_room_id': room.id or False})
        line.write({'av_parent_line_id': False, 'av_sort': sort})

    def _av_room_pool(self, room):
        """Lines of a room, or the lines with no room yet when room is empty."""
        return room.line_ids if room else self.order_line.filtered(
            lambda l: not l.av_room_id and not l.display_type and l.av_kind not in FACTOR_KINDS)

    # --- alternates
    def _avop_add_alternate(self, line_id, product_tmpl_id, vendor_pricing_id=False):
        line = self._line(line_id)
        tmpl = self.env['product.template'].browse(int(product_tmpl_id))
        pricing = self.env['av.vendor.pricing'].browse(int(vendor_pricing_id)) if vendor_pricing_id else tmpl._av_default_pricing()
        cost = pricing.effective_cost if pricing else tmpl.av_quote_cost
        msrp = (pricing.msrp if pricing else 0.0) or tmpl.av_msrp
        map_price = pricing.map_price if pricing else 0.0
        alt = self.env['av.quote.alternate'].create({
            'line_id': line.id, 'product_tmpl_id': tmpl.id, 'vendor_pricing_id': pricing.id or False,
            'cost': cost, 'msrp': msrp, 'map_price': map_price,
            'price_unit': self._av_default_price(cost, msrp, map_price, tmpl),
            'sequence': len(line.av_alternate_ids) + 1, 'name': tmpl.display_name,
        })
        return {'alternate_id': alt.id}

    def _avop_select_alternate(self, alternate_id):
        """Customer picked the alternate: swap it into the line; the old product becomes an alternate."""
        alt = self.env['av.quote.alternate'].browse(int(alternate_id))
        line = alt.line_id
        if line.order_id != self:
            raise UserError(_('That option is not on this quote.'))
        old = {
            'product_tmpl_id': line.product_id.product_tmpl_id.id, 'vendor_pricing_id': line.av_vendor_pricing_id.id,
            'cost': line.av_cost, 'msrp': line.av_msrp, 'map_price': line.av_map, 'price_unit': line.price_unit,
            'discount': line.discount, 'name': line.name,
        }
        new_tmpl = alt.product_tmpl_id
        line.write({
            'product_id': new_tmpl.product_variant_id.id,
            'av_vendor_pricing_id': alt.vendor_pricing_id.id or False,
            'av_cost': alt.cost, 'av_msrp': alt.msrp, 'av_map': alt.map_price,
            'name': new_tmpl.get_product_multiline_description_sale() if hasattr(new_tmpl, 'get_product_multiline_description_sale') else new_tmpl.display_name,
        })
        line.write({'price_unit': alt.price_unit})
        line._av_set_discount('pct', alt.discount or 0.0)
        alt.write(old)
        return {'line_id': line.id}

    def _avop_remove_alternate(self, alternate_id):
        alt = self.env['av.quote.alternate'].browse(int(alternate_id))
        if alt.line_id.order_id == self:
            alt.unlink()

    def _avop_update_alternate(self, alternate_id, price_unit=None, vendor_pricing_id=None):
        alt = self.env['av.quote.alternate'].browse(int(alternate_id))
        if alt.line_id.order_id != self:
            return
        vals = {}
        if price_unit is not None:
            vals['price_unit'] = float(price_unit)
        if vendor_pricing_id:
            p = self.env['av.vendor.pricing'].browse(int(vendor_pricing_id))
            vals.update(vendor_pricing_id=p.id, cost=p.effective_cost, msrp=p.msrp or alt.msrp, map_price=p.map_price)
        alt.write(vals)

    # --- factors / header
    def _avop_set_factors(self, enabled=None, extras_pct=None, labor_pct=None, shipping_pct=None):
        vals = {}
        if enabled is not None:
            vals['av_factor_enabled'] = bool(enabled)
        for key in ('extras_pct', 'labor_pct', 'shipping_pct'):
            v = locals()[key]
            if v is not None:
                vals['av_' + key] = max(0.0, float(v))
        self.write(vals)
        if 'av_factor_enabled' in vals:
            for line in self.order_line.filtered(lambda l: l.av_kind == 'labor'):
                tmpl = line.product_id.product_tmpl_id
                line.price_unit = 0.0 if self.av_factor_enabled else tmpl.list_price * (line.av_hours or 1)

    def _avop_add_factor(self, name=False, pct=0.0, base='equipment'):
        f = self.env['av.quote.factor'].create({
            'order_id': self.id, 'name': (name or '').strip() or _('Other factor'), 'pct': max(0.0, float(pct or 0)),
            'base': base if base in dict(FACTOR_BASES) else 'equipment',
            'sequence': (max(self.av_factor_ids.mapped('sequence') or [0]) + 10)})
        return {'factor_id': f.id}

    def _avop_update_factor(self, factor_id, name=None, pct=None, base=None):
        f = self.av_factor_ids.filtered(lambda x: x.id == int(factor_id))
        if not f:
            raise UserError(_('That factor is not on this quote.'))
        vals = {}
        if name is not None:
            vals['name'] = name.strip() or f.name
        if pct is not None:
            vals['pct'] = max(0.0, float(pct or 0))
        if base is not None and base in dict(FACTOR_BASES):
            vals['base'] = base
        f.write(vals)

    def _avop_remove_factor(self, factor_id):
        self.av_factor_ids.filtered(lambda x: x.id == int(factor_id)).unlink()

    def _avop_reset_factors(self):
        """Back to the company defaults (Quote Defaults)."""
        c = self.company_id
        self.write({'av_extras_pct': c.av_extras_pct, 'av_labor_pct': c.av_labor_pct, 'av_shipping_pct': c.av_shipping_pct})
        self.av_factor_ids.unlink()
        self._av_init_factors()

    def _avop_add_manual_labor(self, hours=0.1, description=False, rate=None, parent_id=False, room_id=False,
                               system_id=False):
        """Quick priced labor line ("0.1 hr setup"): hours x rate, outside the factor base."""
        parent = self._line(parent_id) if parent_id else self.env['sale.order.line']
        system = parent.av_system_id if parent else (self._system(system_id) if system_id else self.env['av.quote.system'])
        if parent:
            room = parent.av_room_id
        elif room_id:
            room = self._room(room_id)
        elif system_id:
            room = self.env['av.quote.room']  # labor for a system, room not known yet
        else:
            room = self.av_room_ids.sorted(lambda r: (r.sequence, r.id))[-1:] or \
                self.env['av.quote.room'].browse(self._avop_add_room(_('Main Room'))['room_id'])
        hours = float(hours or 0) or 0.1
        rate = self.company_id.av_labor_rate if rate in (None, False, '') else float(rate)
        product = self.env.ref('av_products.product_av_labor_manual')
        desc = (description or '').strip() or _('Setup')
        if parent:
            desc = _('%(what)s: %(item)s', what=desc, item=parent.product_id.product_tmpl_id.name)
        siblings = self._av_room_pool(room).filtered(lambda l: l.av_parent_line_id == parent and l.av_kind != 'section')
        line = self.env['sale.order.line'].create({
            'order_id': self.id, 'product_id': product.id, 'product_uom_qty': hours, 'name': desc,
            'av_room_id': room.id or False, 'av_system_id': system.id or False, 'av_parent_line_id': parent.id or False, 'av_kind': 'labor_manual',
            'av_fx_extras': False, 'av_fx_labor': False, 'av_fx_shipping': False, 'av_cost': 0.0, 'av_sort': max(siblings.mapped('av_sort') or [0]) + 10,
        })
        line.write({'price_unit': rate})
        return {'line_id': line.id}

    def _avop_set_partner(self, partner_id=False, partner_name=False):
        if not partner_id and partner_name:
            partner_id = self.env['res.partner'].create({'name': partner_name, 'customer_rank': 1}).id
        if partner_id:
            self.partner_id = int(partner_id)

    def _avop_set_title(self, title):
        self.client_order_ref = title or False

    # --- inline creation
    def _avop_create_vendor(self, name, product_tmpl_id=False, vendor_sku=False, dealer_cost=0.0, msrp=0.0,
                            map_price=0.0, line_id=False, email=False, phone=False):
        name = (name or '').strip()
        if not name:
            raise UserError(_('Type the supplier name.'))
        partner = self.env['res.partner'].search([('name', '=ilike', name), ('is_company', '=', True)], limit=1)
        if not partner:
            partner = self.env['res.partner'].create({'name': name, 'is_company': True, 'supplier_rank': 1,
                                                      'email': email or False, 'phone': phone or False})
        elif not partner.supplier_rank:
            partner.supplier_rank = 1
        result = {'vendor_id': partner.id}
        if product_tmpl_id:
            tmpl = self.env['product.template'].browse(int(product_tmpl_id))
            pricing = self.env['av.vendor.pricing'].search(
                [('product_template_id', '=', tmpl.id), ('vendor_id', '=', partner.id)], limit=1)
            vals = {'dealer_cost': float(dealer_cost or 0), 'msrp': float(msrp or 0), 'map_price': float(map_price or 0)}
            if pricing:
                pricing.write({k: v for k, v in vals.items() if v})
            else:
                pricing = self.env['av.vendor.pricing'].create(dict(
                    vals, product_template_id=tmpl.id, vendor_id=partner.id,
                    vendor_sku=vendor_sku or tmpl.av_mpn or tmpl.default_code or tmpl.name))
            result['vendor_pricing_id'] = pricing.id
            if line_id:
                self._avop_update_line(line_id, vendor_pricing_id=pricing.id)
        return result

    def _avop_create_product(self, name=False, brand=False, brand_id=False, mpn=False, equipment_type=False,
                             equipment_type_id=False, keywords=False, is_labor=False, labor_hours=0.0,
                             vendor_id=False, vendor_name=False, vendor_sku=False, dealer_cost=0.0, msrp=0.0,
                             map_price=0.0, add=True, room_id=False, qty=1, parent_id=False, description=False,
                             command_id=False, action_index=None, system_id=False, unassigned=False):
        Manufacturer = self.env['av.manufacturer']
        if not brand_id and brand:
            m = Manufacturer.search([('name', '=ilike', brand.strip())], limit=1)
            brand_id = (m or Manufacturer.create({'name': brand.strip()})).id
        if not equipment_type_id and equipment_type:
            t = self.env['av.equipment.type'].search([('name', '=ilike', equipment_type.strip())], limit=1)
            equipment_type_id = (t or self.env['av.equipment.type'].create({'name': equipment_type.strip()})).id
        if brand_id and mpn:
            dup = self.env['product.template'].search([('av_manufacturer_id', '=', int(brand_id)),
                                                       ('av_mpn', '=ilike', mpn.strip())], limit=1)
            if dup:
                raise UserError(_('%s is already in the catalog as "%s". Pick it from the search instead.',
                                  mpn, dup.display_name))
        brand_name = Manufacturer.browse(int(brand_id)).name if brand_id else ''
        if not name:
            name = ' '.join(x for x in [brand_name, mpn, equipment_type] if x) or _('New item')
        tmpl = self.env['product.template'].create({
            'name': name.strip(),
            'type': 'service' if is_labor else 'consu',
            'sale_ok': True,
            'purchase_ok': not is_labor,
            'av_manufacturer_id': int(brand_id) if brand_id else False,
            'av_mpn': (mpn or '').strip() or False,
            'av_equipment_type_id': int(equipment_type_id) if equipment_type_id else False,
            'av_keywords': keywords or False,
            'av_labor_hours': float(labor_hours or 0),
            'description_sale': description or False,
            'list_price': float(msrp or 0) or float(map_price or 0),
            'standard_price': float(dealer_cost or 0),
        })
        if vendor_id or vendor_name:
            if vendor_id:
                self.env['av.vendor.pricing'].create({
                    'product_template_id': tmpl.id, 'vendor_id': int(vendor_id),
                    'vendor_sku': vendor_sku or mpn or name, 'dealer_cost': float(dealer_cost or 0),
                    'msrp': float(msrp or 0), 'map_price': float(map_price or 0)})
            else:
                self._avop_create_vendor(vendor_name, product_tmpl_id=tmpl.id, vendor_sku=vendor_sku,
                                         dealer_cost=dealer_cost, msrp=msrp, map_price=map_price)
            tmpl.av_preferred_vendor_pricing_id = tmpl.av_vendor_pricing_ids[:1]
        result = {'product_tmpl_id': tmpl.id}
        if command_id:
            cmd = self.av_command_ids.filtered(lambda c: c.id == int(command_id))
            if cmd and action_index is not None:
                cmd._resolve_created(int(action_index), tmpl)
            return result
        if add:
            result.update(self._avop_add_product(tmpl.id, room_id=room_id, qty=qty, parent_id=parent_id,
                                                 system_id=system_id, unassigned=unassigned))
        return result

    # --- recommendations
    def _avop_recommendations(self, line_id):
        line = self._line(line_id)
        return {'line_id': line.id, 'recommendations': line.product_id.product_tmpl_id.av_recommendations(
            exclude_ids=(line.av_child_line_ids.mapped('product_id.product_tmpl_id').ids))}

    # --- dictation
    def _avop_command(self, text, room_id=False, preview=False, system_id=False):
        cmd = self.env['av.quote.command'].create({'order_id': self.id, 'text': text,
                                                   'context_room_id': room_id or False,
                                                   'context_system_id': system_id or False})
        cmd._run_local(auto_apply=not preview)
        return {'command_id': cmd.id}

    def _avop_command_apply(self, command_id, choices=None):
        cmd = self._cmd(command_id)
        cmd._apply(choices or {})
        return {'command_id': cmd.id}

    def _avop_command_undo(self, command_id):
        cmd = self._cmd(command_id)
        cmd._undo()
        return {'command_id': cmd.id}

    def _avop_command_dismiss(self, command_id):
        cmd = self._cmd(command_id)
        if cmd.state in ('preview', 'queued', 'error'):
            cmd.state = 'dismissed'

    def _avop_command_to_bot(self, command_id):
        cmd = self._cmd(command_id)
        cmd._queue_to_bridge(force=True)
        return {'command_id': cmd.id}

    def _avop_refresh(self):
        self.av_command_ids.filtered(lambda c: c.state == 'queued')._collect_bridge_result()

    def _cmd(self, command_id):
        cmd = self.av_command_ids.filtered(lambda c: c.id == int(command_id))
        if not cmd:
            raise UserError(_('Command not found.'))
        return cmd

    # ------------------------------------------------------------------ search helpers (no data refresh)
    @api.model
    def av_builder_search(self, query, limit=12):
        return self.env['product.template'].av_quote_search(query, limit=limit)

    @api.model
    def av_builder_lookup(self, what, query='', limit=8):
        """Small autocomplete helper for the inline modals: partners, vendors, brands, equipment types."""
        query = (query or '').strip()
        if what == 'customer':
            recs = self.env['res.partner'].search([('name', 'ilike', query)], limit=limit, order='customer_rank desc, name')
        elif what == 'vendor':
            recs = self.env['res.partner'].search([('name', 'ilike', query), ('supplier_rank', '>', 0)], limit=limit)
        elif what == 'brand':
            recs = self.env['av.manufacturer'].search([('name', 'ilike', query)], limit=limit)
        elif what == 'type':
            recs = self.env['av.equipment.type'].search([('name', 'ilike', query)], limit=limit)
        else:
            return []
        return [{'id': r.id, 'name': r.display_name} for r in recs]


def _fmt_pct(v):
    return ('%g' % float_round(v or 0.0, 2))


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    av_room_id = fields.Many2one('av.quote.room', string='Room', ondelete='cascade', index=True)
    av_parent_line_id = fields.Many2one('sale.order.line', string='Accessory Of', ondelete='cascade', index=True)
    av_child_line_ids = fields.One2many('sale.order.line', 'av_parent_line_id', string='Accessories')
    av_kind = fields.Selection(LINE_KINDS, string='AV Line Kind', default='equipment')
    av_sort = fields.Integer(string='Builder Order', default=10)
    av_unassigned_heading = fields.Boolean(copy=False)  # v1.9 "General / Unassigned" section line
    av_vendor_pricing_id = fields.Many2one('av.vendor.pricing', string='Supplier Line', ondelete='set null')
    av_vendor_id = fields.Many2one(related='av_vendor_pricing_id.vendor_id', string='Supplier')
    av_cost = fields.Float(string='Unit Cost', digits='Product Price')
    av_msrp = fields.Float(string='MSRP', digits='Product Price')
    av_map = fields.Float(string='MAP', digits='Product Price')
    av_discount_mode = fields.Selection([('pct', '%'), ('amount', '$')], default='pct')
    av_discount_amount = fields.Float(string='Discount $', digits='Product Price')
    av_hours = fields.Float(string='Hours / Unit (internal)')
    av_qty_ratio = fields.Float(string='Qty per Parent Unit')
    av_alternate_ids = fields.One2many('av.quote.alternate', 'line_id', string='Alternates')
    # v1.7 per-factor chips (all on by default); the master checkbox is "all chips on".
    av_fx_extras = fields.Boolean(string='Extras (E)', default=True)
    av_fx_labor = fields.Boolean(string='Labor (L)', default=True)
    av_fx_shipping = fields.Boolean(string='Shipping (S)', default=True)
    av_fx_off_factor_ids = fields.Many2many('av.quote.factor', 'av_line_factor_off_rel', 'line_id', 'factor_id',
                                            string='Custom Factors Off', copy=False)  # remapped in sale.order.copy
    av_include_factors = fields.Boolean(
        string='Include in Factors', compute='_compute_av_include_factors', inverse='_inverse_av_include_factors',
        store=True, readonly=False, copy=False,
        help='Checked (normal) = every factor chip (E / L / S and custom) is on. Unchecking turns them all off: '
             'the line is sold at its own price only. Use the chips for per-factor control, e.g. extras and '
             'shipping but no labor on battery backups that take two minutes to plug in.')
    av_factor_state = fields.Selection([('all', 'All factors'), ('some', 'Some factors'), ('none', 'No factors')],
                                       compute='_compute_av_factor_state')

    def _av_chips(self):
        self.ensure_one()
        return [self.av_fx_extras, self.av_fx_labor, self.av_fx_shipping] + \
               [f not in self.av_fx_off_factor_ids for f in self.order_id.av_factor_ids]

    @api.depends('av_fx_extras', 'av_fx_labor', 'av_fx_shipping', 'av_fx_off_factor_ids', 'order_id.av_factor_ids')
    def _compute_av_include_factors(self):
        for line in self:
            line.av_include_factors = all(line._av_chips())

    @api.depends('av_fx_extras', 'av_fx_labor', 'av_fx_shipping', 'av_fx_off_factor_ids', 'order_id.av_factor_ids')
    def _compute_av_factor_state(self):
        for line in self:
            on = line._av_chips()
            line.av_factor_state = 'all' if all(on) else 'some' if any(on) else 'none'

    def _inverse_av_include_factors(self):
        for line in self:
            v = bool(line.av_include_factors)
            line.write({'av_fx_extras': v, 'av_fx_labor': v, 'av_fx_shipping': v,
                        'av_fx_off_factor_ids': [(5, 0, 0)] if v else [(6, 0, line.order_id.av_factor_ids.ids)]})
    av_factor_id = fields.Many2one('av.quote.factor', string='Factor', ondelete='cascade')

    def _av_set_discount(self, mode, value):
        for line in self:
            value = float(value or 0)
            if mode == 'amount':
                gross = line.price_unit * line.product_uom_qty
                pct = min(100.0, value / gross * 100.0) if gross else 0.0
                line.write({'av_discount_mode': 'amount', 'av_discount_amount': value, 'discount': pct})
            else:
                line.write({'av_discount_mode': 'pct', 'discount': max(0.0, min(100.0, value)),
                            'av_discount_amount': 0.0})
