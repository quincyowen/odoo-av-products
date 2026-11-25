# -*- coding: utf-8 -*-
"""v1.8: QOS-branded customer quote PDF (replaces the standard sale order PDF for AV quotes).

Everything the template prints comes from _av_report_data(), so the template never touches cost,
MAP, vendor or margin fields: the customer PDF cannot leak them."""
import base64
import io
import logging

from PIL import Image

from odoo import api, fields, models, _

from .av_quote import EQUIPMENT_KINDS, FACTOR_KINDS
from .av_quote_catalog import AV_GROUPS

SERVICE_LABELS = {
    'factor_extras': 'Extras, parts & smalls',
    'factor_labor': 'Installation labor',
    'factor_shipping': 'Shipping & freight',
}


_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    av_pdf_price_style = fields.Selection(
        [('lines', 'Price every line'), ('rooms', 'Room totals only')],
        string='Quote PDF Pricing', default='lines', copy=True,
        help='Price every line: unit price and amount on each line. Room totals only: lines are listed with '
             'quantities, and only room subtotals, services and totals carry prices.')
    av_pdf_grouping = fields.Selection(
        [('room', 'By room'), ('category', 'By category')], string='Quote PDF Grouping', default='room', copy=True,
        help='Follows the By Room / By Category switch in the quote builder.')

    def _avop_set_pdf(self, price_style=None, grouping=None):
        vals = {}
        if price_style in ('lines', 'rooms'):
            vals['av_pdf_price_style'] = price_style
        if grouping in ('room', 'category'):
            vals['av_pdf_grouping'] = grouping
        if vals:
            self.write(vals)
        return {}

    def _av_report_logo(self):
        """Company logo as a PNG data URI: Odoo 18 keeps logos as WebP, which wkhtmltopdf cannot draw."""
        logo = self.company_id.logo
        if not logo:
            return False
        try:
            raw = base64.b64decode(logo)
            if raw[:4] == b'RIFF':
                from PIL import WebPImagePlugin  # noqa: F401 - Odoo only pre-registers BMP/GIF/JPEG/PNG
            img = Image.open(io.BytesIO(raw))
            img.thumbnail((900, 450))
            buf = io.BytesIO()
            img.convert('RGBA').save(buf, format='PNG', optimize=True)
            png = buf.getvalue()
            return 'data:image/png;base64,' + base64.b64encode(png).decode()
        except Exception:  # noqa: BLE001 - a bad logo must never block a quote
            _logger.warning('av_products: company logo could not be converted for the quote PDF', exc_info=True)
            return False

    # ------------------------------------------------------------------ report data
    def _av_report_line(self, l, indent=False):
        p = l.product_id.product_tmpl_id
        manual = l.av_kind == 'labor_manual'
        custom = l.av_kind == 'custom' or not p
        title = (l.name or '').split('\n')[0].strip() if (manual or custom) else (p.name or l.name or '')
        rest = (l.name or '').split('\n', 1)[1].strip() if '\n' in (l.name or '') and (manual or custom) else ''
        ref = ' · '.join(x for x in ((p.av_manufacturer_id.name if p and not manual else ''),
                                     (p.av_mpn if p and not manual else '')) if x)
        return {
            'id': l.id,
            'title': title or p.display_name or '',
            'ref': ref,
            'note': rest,
            'qty': l.product_uom_qty,
            'uom': (_('hr') if manual else (l.product_uom.name if l.product_uom and l.product_uom.name not in
                                            ('Units', 'Unit(s)', 'Unit') else '')),
            'unit': l.price_unit,
            'discount': l.discount,
            'subtotal': l.price_subtotal,
            'indent': bool(indent),
            'where': '',
            'manual_labor': manual,
        }

    def _av_report_data(self):
        """Customer-safe structure for the quote PDF."""
        self.ensure_one()
        so = self
        cur = so.currency_id
        lines = so.order_line.filtered(lambda l: not l.display_type).sorted(lambda l: (l.sequence, l.id))

        def shown(l):
            if l.av_kind in FACTOR_KINDS:
                return False
            if l.av_kind == 'labor' and not l.price_subtotal:
                return False  # internal hour estimates: their price is in the labor factor
            return True

        items = lines.filtered(shown)

        def tree(ls):
            """Parents in order, each followed by its accessories (whatever the stored sequence)."""
            out = []

            def walk(l, depth):
                if l in out:
                    return
                out.append(l)
                for c in ls.filtered(lambda c, l=l: c.av_parent_line_id == l):
                    walk(c, depth + 1)
            for l in ls.filtered(lambda l: not l.av_parent_line_id or l.av_parent_line_id not in ls):
                walk(l, 0)
            for l in ls:      # anything left (parent loop) still prints
                walk(l, 0)
            return self.env['sale.order.line'].concat(*out) if out else self.env['sale.order.line']
        groups = []
        if so.av_pdf_grouping == 'category':
            def gkey(l):
                if l.av_kind in ('labor', 'labor_manual'):
                    return 'labor'
                p = l.product_id.product_tmpl_id
                g = p.av_group or 'other'
                if g == 'other' and l.av_parent_line_id:
                    g = l.av_parent_line_id.product_id.product_tmpl_id.av_group or 'other'
                return g
            names = dict(AV_GROUPS, labor=_('Labor'))
            order = [k for k, _l in AV_GROUPS] + ['labor']
            for key in order + sorted({gkey(l) for l in items} - set(order)):
                gl = items.filtered(lambda l, key=key: gkey(l) == key)
                if gl:
                    groups.append({'name': names.get(key, key.title()), 'description': '',
                                   'rows': [so._av_report_line(l) for l in gl],
                                   'subtotal': cur.round(sum(gl.mapped('price_subtotal')))})
        elif so.av_pdf_grouping == 'system':
            # v1.9: grouped by system; each line says which room it is in (if it has one yet)
            def rows_of(ls):
                out = []
                for l in tree(ls):
                    r = so._av_report_line(l, indent=l.av_parent_line_id and l.av_parent_line_id in ls)
                    if not r['indent']:
                        r['where'] = l.av_room_id.name or ''
                    out.append(r)
                return out
            for system in so.av_system_ids.sorted(lambda r: (r.sequence, r.id)):
                sl = items.filtered(lambda l, system=system: l.av_system_id == system)
                if sl:
                    groups.append({'name': system.name, 'description': '', 'rows': rows_of(sl),
                                   'subtotal': cur.round(sum(sl.mapped('price_subtotal')))})
            loose = items.filtered(lambda l: not l.av_system_id)
            if loose:
                groups.append({'name': _('General') if groups else _('Equipment'), 'description': '',
                               'rows': rows_of(loose), 'subtotal': cur.round(sum(loose.mapped('price_subtotal')))})
        else:
            for room in so.av_room_ids.sorted(lambda r: (r.sequence, r.id)):
                rl = tree(items.filtered(lambda l, room=room: l.av_room_id == room))
                if not rl:
                    continue
                groups.append({'name': room.name, 'description': room.description or '',
                               'rows': [so._av_report_line(l, indent=l.av_parent_line_id) for l in rl],
                               'subtotal': cur.round(sum(rl.mapped('price_subtotal')))})
            loose = tree(items.filtered(lambda l: not l.av_room_id))
            if loose:
                groups.append({'name': _('General / Unassigned'), 'description': '',
                               'rows': [so._av_report_line(l, indent=l.av_parent_line_id) for l in loose],
                               'subtotal': cur.round(sum(loose.mapped('price_subtotal')))})

        services = []
        for l in lines.filtered(lambda l: l.av_kind in FACTOR_KINDS and l.price_subtotal):
            label = SERVICE_LABELS.get(l.av_kind) or (l.av_factor_id.name if l.av_factor_id else (l.name or '').split(' (')[0])
            services.append({'title': label, 'subtotal': l.price_subtotal})
        services_total = cur.round(sum(s['subtotal'] for s in services))

        options = []
        for l in lines.filtered(lambda l: l.av_alternate_ids and shown(l)):
            mult = so._av_factor_multiplier(l) if l.av_kind in EQUIPMENT_KINDS else 1.0
            base = l.price_unit * (1 - (l.discount or 0) / 100.0)
            for a in l.av_alternate_ids.sorted(lambda a: (a.sequence, a.id)):
                ap = a.product_tmpl_id
                delta = cur.round((a.price_unit * (1 - (a.discount or 0) / 100.0) - base) * l.product_uom_qty * mult)
                options.append({
                    'room': l.av_room_id.name or (l.av_system_id.name if so.av_pdf_grouping == 'system' else ''),
                    'base': (l.product_id.product_tmpl_id.name or l.name or '').split('\n')[0],
                    'qty': l.product_uom_qty,
                    'title': ap.name or a.name or '',
                    'ref': ' · '.join(x for x in (ap.av_manufacturer_id.name, ap.av_mpn) if x),
                    'delta': delta,
                })
        equipment_total = cur.round(sum(g['subtotal'] for g in groups))
        return {
            'style': so.av_pdf_price_style or 'lines',
            'groups': groups,
            'equipment_total': equipment_total,
            'services': services,
            'services_total': services_total,
            'options': options,
            'untaxed': so.amount_untaxed,
            'tax': so.amount_tax,
            'total': so.amount_total,
            'has_discount': any(r['discount'] for g in groups for r in g['rows']),
        }
