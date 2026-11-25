"""av_products 1.11: product images + product page URL finder (box bridge), margin vs MAP,
quote <-> product navigation, quote approval buttons."""
import base64
import io
import json
import logging
import os

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config

_logger = logging.getLogger(__name__)

IMAGE_BRIDGE_PARAM = 'av_products.image_bridge_dir'
IMAGE_SOURCES = [
    ('manual', 'Uploaded by hand'),
    ('manufacturer', 'Manufacturer website'),
    ('vendor', 'Vendor website'),
    ('specifi', 'Specifi'),
    ('dtools', 'D-Tools'),
    ('other', 'Other'),
]
# Images from these sources are not replaced by a later web search unless someone asks again (Find again).
PREFERRED_SOURCES = ('manual', 'specifi', 'dtools')


def _png_or_jpeg(b64):
    """Return base64 PNG/JPEG (wkhtmltopdf cannot draw WebP/GIF); converts with Pillow when needed."""
    if not b64:
        return b64
    raw = base64.b64decode(b64)
    if raw[:8] == b'\x89PNG\r\n\x1a\n' or raw[:3] == b'\xff\xd8\xff':
        return b64 if isinstance(b64, bytes) else b64.encode()
    from PIL import Image
    img = Image.open(io.BytesIO(raw))
    buf = io.BytesIO()
    img.convert('RGBA').save(buf, format='PNG', optimize=True)
    return base64.b64encode(buf.getvalue())


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    # ---- image + product page finder
    av_product_url = fields.Char(string='Product Page URL',
                                 help='Manufacturer (or vendor) web page for this exact model.')
    av_image_source = fields.Selection(IMAGE_SOURCES, string='Image Source')
    av_image_source_url = fields.Char(string='Image Found At')
    av_image_confidence = fields.Integer(string='Match Confidence %')
    av_image_check = fields.Boolean(string='Check This Image',
                                    help='The image finder was not completely sure this is the right product.')
    av_image_hint = fields.Text(string='AI Hint',
                                help='Tell the image finder what to look for, e.g. "black version" or a page URL, '
                                     'then click Find Again.')
    av_image_state = fields.Selection(
        [('none', 'Not searched'), ('queued', 'Waiting for Grok Bot'), ('searching', 'Grok Bot is searching'),
         ('done', 'Found'), ('flagged', 'Found, please check'), ('not_found', 'Not found')],
        string='Image Search', default='none', copy=False)
    av_image_note = fields.Char(string='Image Search Note', copy=False)
    av_image_searched = fields.Datetime(string='Image Searched', copy=False)

    # ---- margin vs MAP (else MSRP)
    av_map = fields.Float(string='MAP', digits='Product Price', compute='_compute_av_margin',
                          help='Lowest MAP reported by any vendor line.')
    av_margin_pct = fields.Float(string='Margin %', digits=(16, 1), compute='_compute_av_margin')
    av_margin_basis = fields.Char(string='Margin Basis', compute='_compute_av_margin')
    av_margin_label = fields.Char(string='Margin', compute='_compute_av_margin')

    # ---- quotes using this product
    av_quote_count = fields.Integer(string='Quotes', compute='_compute_av_quote_count')

    @api.depends('av_vendor_pricing_ids.map_price', 'av_vendor_pricing_ids.active', 'av_msrp', 'av_quote_cost')
    def _compute_av_margin(self):
        for p in self:
            maps = [m for m in p.av_vendor_pricing_ids.filtered('active').mapped('map_price') if m and m > 0]
            p.av_map = min(maps) if maps else 0.0
            cost = p.av_quote_cost or 0.0
            basis_price, basis = (p.av_map, 'MAP') if p.av_map else ((p.av_msrp, 'MSRP') if p.av_msrp else (0.0, ''))
            if basis_price and cost:
                p.av_margin_pct = (basis_price - cost) / basis_price * 100.0
                p.av_margin_basis = basis
                p.av_margin_label = _('%(pct).1f%% vs %(basis)s', pct=p.av_margin_pct, basis=basis)
            else:
                p.av_margin_pct = 0.0
                p.av_margin_basis = basis
                p.av_margin_label = _('No MAP or MSRP yet') if not basis else _('No cost yet')

    def _compute_av_quote_count(self):
        data = {}
        if self.ids:
            self.env.cr.execute("""
                SELECT pp.product_tmpl_id, COUNT(DISTINCT sol.order_id)
                  FROM sale_order_line sol JOIN product_product pp ON pp.id = sol.product_id
                  JOIN sale_order so ON so.id = sol.order_id
                 WHERE pp.product_tmpl_id IN %s AND so.state != 'cancel'
                 GROUP BY pp.product_tmpl_id""", (tuple(self.ids),))
            data = dict(self.env.cr.fetchall())
        for p in self:
            p.av_quote_count = data.get(p.id, 0)

    def action_av_open_quotes(self):
        self.ensure_one()
        orders = self.env['sale.order.line'].search([('product_id.product_tmpl_id', '=', self.id)]).mapped('order_id')
        action = self.env['ir.actions.act_window']._for_xml_id('av_products.action_av_quotes')
        action.update({'domain': [('id', 'in', orders.ids)], 'name': _('Quotes using %s', self.display_name),
                       'context': {'create': False}})
        return action

    # ---- image buttons
    def action_av_image_find_again(self):
        self.write({'av_image_state': 'queued', 'av_image_note': _('Waiting for Grok Bot to search again.')})
        return True

    def action_av_image_looks_right(self):
        self.write({'av_image_check': False, 'av_image_state': 'done',
                    'av_image_note': _('Checked by %s', self.env.user.name)})
        return True

    def action_av_image_upload(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Upload product image'),
            'res_model': 'av.image.upload.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_product_tmpl_id': self.id},
        }

    # ---- box bridge
    @api.model
    def _av_image_bridge_dir(self):
        path = self.env['ir.config_parameter'].sudo().get_param(IMAGE_BRIDGE_PARAM)
        return path or os.path.join(config['data_dir'], 'av_image_bridge')

    def _av_image_job(self):
        self.ensure_one()
        sellers = self.av_vendor_pricing_ids.filtered('active')
        return {
            'id': self.id,
            'name': self.name or '',
            'manufacturer': self.av_manufacturer_id.name or '',
            'manufacturer_website': self.av_manufacturer_id.website or '',
            'model': self.av_mpn or self.default_code or '',
            'hint': self.av_image_hint or '',
            'product_url': self.av_product_url or '',
            'has_image': bool(self.image_1920),
            'image_source': self.av_image_source or '',
            'vendors': [{'name': s.vendor_id.name or '', 'website': s.vendor_id.website or '',
                         'url': s.vendor_url or '', 'sku': s.vendor_sku or ''} for s in sellers],
        }

    @api.model
    def _cron_av_image_bridge(self, limit=200):
        """Export products waiting for an image search to the box, and apply the box's results."""
        root = self._av_image_bridge_dir()
        qdir, rdir, adir = (os.path.join(root, d) for d in ('queue', 'results', 'archive'))
        for d in (qdir, rdir, adir):
            os.makedirs(d, exist_ok=True)
        todo = self.with_context(active_test=False).search([('av_image_state', '=', 'queued')], limit=limit)
        for p in todo:
            with open(os.path.join(qdir, '%s.json.tmp' % p.id), 'w') as f:
                json.dump(p._av_image_job(), f)
            os.replace(os.path.join(qdir, '%s.json.tmp' % p.id), os.path.join(qdir, '%s.json' % p.id))
        if todo:
            todo.write({'av_image_state': 'searching'})
        applied = 0
        for fn in sorted(os.listdir(rdir)):
            if not fn.endswith('.json'):
                continue
            path = os.path.join(rdir, fn)
            try:
                with open(path) as f:
                    res = json.load(f)
                self.browse(int(res['id'])).exists()._av_image_apply(res)
                applied += 1
            except Exception:  # noqa: BLE001 - one bad result must not block the rest
                _logger.exception('av_products: could not apply image result %s', fn)
            os.replace(path, os.path.join(adir, fn))
        return {'exported': len(todo), 'applied': applied}

    def _av_image_apply(self, res):
        """Apply one result from the box image finder (status found / flagged / not_found / error)."""
        for p in self:
            status = res.get('status')
            source = res.get('source') or 'manufacturer'
            vals = {'av_image_searched': fields.Datetime.now(), 'av_image_note': (res.get('note') or '')[:250]}
            if res.get('product_url') and (not p.av_product_url or source in PREFERRED_SOURCES or status == 'found'):
                vals['av_product_url'] = res['product_url'][:1000]
            if status in ('found', 'flagged') and res.get('image_b64'):
                keep = (p.image_1920 and p.av_image_source in PREFERRED_SOURCES and source not in PREFERRED_SOURCES
                        and not res.get('requested'))
                if keep:
                    vals['av_image_state'] = 'done' if not p.av_image_check else 'flagged'
                    vals['av_image_note'] = _('Kept the %s image; the web search also found one at %s',
                                              dict(IMAGE_SOURCES).get(p.av_image_source), res.get('image_url') or '')[:250]
                else:
                    vals.update({
                        'image_1920': _png_or_jpeg(res['image_b64']),
                        'av_image_source': source,
                        'av_image_source_url': (res.get('image_url') or '')[:1000],
                        'av_image_confidence': int(res.get('confidence') or 0),
                        'av_image_check': status == 'flagged',
                        'av_image_state': 'flagged' if status == 'flagged' else 'done',
                    })
            elif status == 'not_found':
                vals['av_image_state'] = 'not_found'
            else:
                vals['av_image_state'] = 'not_found'
                vals['av_image_note'] = (_('Search error: %s', res.get('note') or ''))[:250]
            p.write(vals)


class AvImageUploadWizard(models.TransientModel):
    _name = 'av.image.upload.wizard'
    _description = 'Upload a product image'

    product_tmpl_id = fields.Many2one('product.template', required=True)
    image = fields.Image(string='Image', required=True, max_width=1920, max_height=1920)
    product_url = fields.Char(string='Product Page URL (optional)')

    def action_save(self):
        self.ensure_one()
        vals = {'image_1920': _png_or_jpeg(self.image), 'av_image_source': 'manual', 'av_image_source_url': False,
                'av_image_confidence': 100, 'av_image_check': False, 'av_image_state': 'done',
                'av_image_note': _('Uploaded by %s', self.env.user.name)}
        if self.product_url:
            vals['av_product_url'] = self.product_url
        self.product_tmpl_id.write(vals)
        return {'type': 'ir.actions.act_window_close'}


class AvVendorPricing(models.Model):
    _inherit = 'av.vendor.pricing'

    margin_pct = fields.Float(string='Margin %', compute='_compute_av_margin_basis', digits=(16, 1),
                              help='Margin against MAP when this vendor reports a MAP, otherwise against MSRP.')
    margin_basis = fields.Char(string='Margin vs', compute='_compute_av_margin_basis')

    @api.depends('effective_cost', 'map_price', 'msrp')
    def _compute_av_margin_basis(self):
        for l in self:
            price, basis = (l.map_price, 'MAP') if l.map_price else ((l.msrp, 'MSRP') if l.msrp else (0.0, ''))
            l.margin_basis = basis
            l.margin_pct = (price - l.effective_cost) / price * 100.0 if price and l.effective_cost else 0.0


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def action_av_open_product(self):
        self.ensure_one()
        if not self.product_id:
            return False
        return {'type': 'ir.actions.act_window', 'res_model': 'product.template', 'view_mode': 'form',
                'res_id': self.product_id.product_tmpl_id.id, 'target': 'current'}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    av_pdf_images = fields.Boolean(string='Product pictures on the PDF', default=True)

    def action_av_send_for_approval(self):
        """'Send to client for approval' = Odoo's quote e-mail (the client can accept / sign online)."""
        self.ensure_one()
        return self.action_quotation_send()

    def action_av_mark_approved(self):
        """'Mark manually approved' = confirm the quote (client approved by phone, paper, etc.)."""
        return self.action_confirm()

    def _av_report_line(self, l, indent=False):
        row = super()._av_report_line(l, indent=indent)
        row['image'] = False
        p = l.product_id.product_tmpl_id
        if self.av_pdf_images and p and p.image_128 and l.av_kind not in ('labor_manual', 'labor', 'custom'):
            try:
                row['image'] = 'data:image/png;base64,' + _png_or_jpeg(p.image_128).decode()
            except Exception:  # noqa: BLE001 - a bad picture must never block a quote
                _logger.warning('av_products: product image %s could not be used on the PDF', p.id)
        return row

    def av_builder_data(self):
        data = super().av_builder_data()
        lines = data.get('lines') if isinstance(data, dict) else None
        if lines:
            tmpl_ids = {l.get('product_tmpl_id') for l in lines if l.get('product_tmpl_id')}
            with_img = set(self.env['product.template'].browse(list(tmpl_ids)).filtered('image_128').ids)
            flagged = set(self.env['product.template'].browse(list(tmpl_ids)).filtered('av_image_check').ids)
            for l in lines:
                t = l.get('product_tmpl_id')
                l['has_image'] = t in with_img
                l['image_check'] = t in flagged
        return data


class AvPricelistInbox(models.Model):
    _inherit = 'av.pricelist.inbox'

    def action_approve(self):
        """v1.11: products from an approved price list that have no picture yet go to the picture finder."""
        res = super().action_approve()
        from ..tools.price_list_parser import mpn_key  # noqa: PLC0415
        for inbox in self.filtered(lambda i: i.state == 'done'):
            keys = {mpn_key(l.mpn) for l in inbox.line_ids.filtered('include') if l.mpn} - {False, None, ''}
            if not keys:
                continue
            todo = self.env['product.template'].search([('av_mpn_key', 'in', list(keys)), ('image_1920', '=', False),
                                                        ('av_image_state', 'in', ('none', False))])
            todo.write({'av_image_state': 'queued', 'av_image_note': _('Waiting for Grok Bot (new from a price list).')})
        return res
