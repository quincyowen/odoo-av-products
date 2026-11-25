# -*- coding: utf-8 -*-
"""v1.4 quote builder: catalog side (search index, category groups, recommendations)."""
import math
import re

from odoo import api, fields, models, _

from ..tools.quote_command_parser import tokens, token_variants, mpn_compact

AV_GROUPS = [
    ('audio', 'Audio'),
    ('video', 'Video'),
    ('network', 'Network'),
    ('lighting', 'Lighting'),
    ('other', 'Other'),
]
GROUP_HINTS = [
    ('network', r'network|switch|router|access point|\bwap\b|firewall|ethernet|cat ?6|cat ?5|fiber|poe|gateway|wi-?fi'),
    ('video', r'display|\btv\b|television|projector|screen|camera|\bptz\b|hdmi|video|monitor|encoder|decoder|scaler|matrix|lcd|oled|led wall|switcher'),
    ('lighting', r'light|fixture|dmx|luminaire|par\b|wash|spot|moving head|dimmer|led bar'),
    ('audio', r'audio|mic|microphone|speaker|loudspeaker|amp|amplifier|mixer|console|dsp|processor|subwoofer|xlr|\bdi\b|in-?ear|iem|headphone|line array|vocal|dante'),
]


def guess_group(*texts):
    blob = ' '.join(t for t in texts if t).lower()
    for group, pattern in GROUP_HINTS:
        if re.search(pattern, blob):
            return group
    return 'other'


class AvCategory(models.Model):
    _inherit = 'av.category'

    av_group = fields.Selection(AV_GROUPS, string='Quote Group',
                                help='Which section of the quote this category rolls up to (By Category view).')


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    av_keywords = fields.Char(
        string='Search Keywords',
        help='Extra words people use for this item, e.g. "dynamic, handheld, wired, vocal mic". '
             'Used by the quote builder search together with name, model, brand, type and category.')
    av_search_text = fields.Text(
        string='Search Index', compute='_compute_av_search_text', store=True,
        help='Everything the quote builder search looks at, in one place.')
    av_group = fields.Selection(AV_GROUPS, string='Quote Group', compute='_compute_av_group', store=True,
                                readonly=False, help='Audio / video / network / lighting / other.')
    av_labor_hours = fields.Float(
        string='Labor Hours (internal)',
        help='For labor items: estimated hours per unit. Internal only, never printed for the customer.')
    av_recommendation_ids = fields.One2many('av.product.recommendation', 'product_tmpl_id',
                                            string='Recommended With This')

    @api.depends('name', 'default_code', 'av_mpn', 'av_keywords', 'av_customer_descriptor', 'av_short_description',
                 'description_sale', 'categ_id.name',
                 'av_manufacturer_id.name', 'av_equipment_type_id.name', 'av_equipment_type_id.category_id.name',
                 'av_vendor_pricing_ids.vendor_sku', 'av_vendor_pricing_ids.vendor_id.name')
    def _compute_av_search_text(self):
        for p in self:
            parts = [
                p.name, p.default_code, p.av_mpn, mpn_compact(p.av_mpn),
                # split letters/digits so "SM58" also matches "sm 58"
                re.sub(r'(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])', ' ', (p.av_mpn or '').lower()),
                p.av_manufacturer_id.name, p.av_equipment_type_id.name, p.av_equipment_type_id.category_id.name,
                p.categ_id.name if p.categ_id and p.categ_id.name not in ('All', 'Saleable') else '',
                p.av_keywords, p.av_customer_descriptor, p.av_short_description, p.description_sale,
                ' '.join(x for x in p.av_vendor_pricing_ids.mapped('vendor_sku') if x),
                ' '.join(x for x in p.av_vendor_pricing_ids.mapped('vendor_id.name') if x),
            ]
            text = ' | '.join(str(x) for x in parts if x)
            p.av_search_text = re.sub(r'\s+', ' ', text.lower()).strip() or False

    @api.depends('av_equipment_type_id', 'av_equipment_type_id.category_id.av_group',
                 'av_equipment_type_id.category_id.name', 'name', 'av_keywords', 'type')
    def _compute_av_group(self):
        for p in self:
            g = p.av_equipment_type_id.category_id.av_group
            if not g:
                g = guess_group(p.av_equipment_type_id.name, p.av_equipment_type_id.category_id.name,
                                p.name, p.av_keywords)
            p.av_group = g

    # ------------------------------------------------------------------ search
    @api.model
    def av_quote_search(self, query, limit=12):
        """Tokenised, partial, synonym-aware product search for the quote builder.

        Every word must match something (name, model, brand, type, category, keywords,
        vendor SKU); words expand to synonyms (mic/microphone, tv/display, ...).  If no
        product matches every word, fall back to the best partial matches.  Ranking favours
        exact model matches, then items quoted/sold before."""
        toks = tokens(query)
        if not toks:
            return []
        base = [('sale_ok', '=', True)]
        groups = []
        for t in toks:
            variants = sorted(token_variants(t))
            dom = ['|'] * (len(variants) - 1) + [('av_search_text', 'ilike', v) for v in variants]
            groups.append(dom)
        strict = list(base)
        for g in groups:
            strict += g
        products = self.search(strict, limit=200)
        partial = False
        if not products:
            partial = True
            loose = ['|'] * (len(groups) - 1)
            for g in groups:
                loose += g
            products = self.search(base + loose, limit=200)
        history = self._av_history_counts(products.ids)
        q_compact = mpn_compact(query)
        scored = []
        for p in products:
            text = p.av_search_text or ''
            mpn = mpn_compact(p.av_mpn)
            score = 0.0
            hit = 0
            for t in toks:
                variants = token_variants(t)
                if any(v in text for v in variants):
                    hit += 1
                    score += 4
                tc = mpn_compact(t)
                if mpn and tc and tc == mpn:
                    score += 60
                elif mpn and tc and len(tc) >= 3 and mpn.startswith(tc):
                    score += 25
                elif mpn and tc and len(tc) >= 3 and tc in mpn:
                    score += 12
                if p.av_manufacturer_id and t == (p.av_manufacturer_id.name or '').lower():
                    score += 8
                if re.search(r'\b' + re.escape(t), (p.name or '').lower()):
                    score += 3
            if mpn and q_compact and mpn == q_compact:
                score += 40
            if partial:
                score = score * hit / max(1, len(toks))
            sold, quoted = history.get(p.id, (0, 0))
            score += 6 * math.log1p(sold) + 2 * math.log1p(quoted)
            if p.av_vendor_count:
                score += 1
            scored.append((score, p, hit))
        scored.sort(key=lambda x: (-x[0], x[1].name or ''))
        res = []
        for score, p, hit in scored[:limit]:
            d = p._av_card()
            d.update(score=round(score, 1), partial=partial, matched=hit, of=len(toks),
                     times_sold=history.get(p.id, (0, 0))[0], times_quoted=history.get(p.id, (0, 0))[1])
            res.append(d)
        return res

    def _av_card(self):
        self.ensure_one()
        pricing = self._av_default_pricing()
        return {
            'id': self.id,
            'name': self.name,
            'brand': self.av_manufacturer_id.name or '',
            'mpn': self.av_mpn or self.default_code or '',
            'kind': self.av_equipment_type_id.name or '',
            'category': self.av_equipment_type_id.category_id.name or '',
            'group': self.av_group or 'other',
            'is_labor': self.type == 'service',
            'labor_hours': self.av_labor_hours,
            'cost': pricing.effective_cost if pricing else (self.av_quote_cost or self.standard_price),
            'msrp': (pricing.msrp if pricing and pricing.msrp else self.av_msrp) or 0.0,
            'map': pricing.map_price if pricing else 0.0,
            'list_price': self.list_price,
            'vendor': pricing.vendor_id.name if pricing else '',
            'vendor_count': self.av_vendor_count,
            'vendors': [{'id': v.id, 'vendor': v.vendor_id.name, 'cost': v.effective_cost, 'msrp': v.msrp,
                         'map': v.map_price, 'sku': v.vendor_sku, 'stock': v.stock_status or '',
                         'preferred': v == self.av_preferred_vendor_pricing_id,
                         'best': v == self.av_best_vendor_pricing_id}
                        for v in self.av_vendor_pricing_ids.filtered('active').sorted('effective_cost')],
        }

    def _av_default_pricing(self):
        """Preferred vendor line if priced, otherwise the best price (same rule as Quote Cost)."""
        self.ensure_one()
        pref = self.av_preferred_vendor_pricing_id
        if pref and pref.active and pref.effective_cost > 0:
            return pref
        if self.av_best_vendor_pricing_id:
            return self.av_best_vendor_pricing_id
        return self.av_vendor_pricing_ids.filtered('active')[:1]

    @api.model
    def _av_history_counts(self, tmpl_ids):
        """{tmpl_id: (times on confirmed orders, times on quotes)}"""
        if not tmpl_ids:
            return {}
        self.env.cr.execute("""
            SELECT pp.product_tmpl_id,
                   COUNT(DISTINCT so.id) FILTER (WHERE so.state = 'sale'),
                   COUNT(DISTINCT so.id) FILTER (WHERE so.state IN ('draft', 'sent'))
              FROM sale_order_line l
              JOIN sale_order so ON so.id = l.order_id
              JOIN product_product pp ON pp.id = l.product_id
             WHERE pp.product_tmpl_id = ANY(%s) AND l.display_type IS NULL
          GROUP BY pp.product_tmpl_id""", [list(tmpl_ids)])
        return {r[0]: (r[1] or 0, r[2] or 0) for r in self.env.cr.fetchall()}

    # ------------------------------------------------------------------ recommendations
    def av_recommendations(self, exclude_ids=(), limit=6):
        """Accessories / labor that go with this product.

        Favours what was quoted and sold together before (co-occurrence on past sale order
        lines: confirmed orders weigh 3, quotes 1, items attached as accessories of this
        product weigh double), then the manual recommendation table."""
        self.ensure_one()
        cr = self.env.cr
        cr.execute("""
            SELECT p2.product_tmpl_id,
                   SUM(CASE WHEN so.state = 'sale' THEN 3 ELSE 1 END
                       * CASE WHEN l2.av_parent_line_id = l1.id THEN 2 ELSE 1 END) AS w,
                   COUNT(DISTINCT so.id) FILTER (WHERE so.state = 'sale') AS sold,
                   COUNT(DISTINCT so.id) AS seen,
                   AVG(CASE WHEN l1.product_uom_qty > 0 THEN l2.product_uom_qty / l1.product_uom_qty END) AS ratio
              FROM sale_order_line l1
              JOIN product_product p1 ON p1.id = l1.product_id
              JOIN sale_order so ON so.id = l1.order_id AND so.state != 'cancel'
              JOIN sale_order_line l2 ON l2.order_id = l1.order_id AND l2.id != l1.id
                                      AND l2.display_type IS NULL
                                      AND COALESCE(l2.av_kind, 'equipment') NOT IN ('factor_extras', 'factor_labor', 'factor_shipping', 'factor_custom', 'labor_manual')
              JOIN product_product p2 ON p2.id = l2.product_id
             WHERE p1.product_tmpl_id = %s AND p2.product_tmpl_id != %s
               -- accessory-like only: attached to this product before, or a cheaper item / labor
               -- in the same room (a display quoted next to a mic is not a mic accessory)
               AND (l2.av_parent_line_id = l1.id
                    OR ((l1.av_room_id IS NULL OR l1.av_room_id = l2.av_room_id)
                        AND (l2.av_kind = 'labor' OR l2.price_unit < l1.price_unit)))
          GROUP BY p2.product_tmpl_id
          ORDER BY w DESC
             LIMIT 30""", [self.id, self.id])
        scores = {}
        rows = cr.fetchall()
        for tmpl_id, w, sold, seen, ratio in rows:
            if float(w) < 1.5:
                continue  # a single loose co-occurrence on one quote is noise
            scores[tmpl_id] = {'score': float(w), 'sold': sold, 'seen': seen,
                               'qty': max(1, round(float(ratio or 1))), 'source': 'history'}
        for rec in self.av_recommendation_ids:
            d = scores.setdefault(rec.recommended_tmpl_id.id, {'score': 0.0, 'sold': 0, 'seen': 0,
                                                               'qty': rec.qty or 1, 'source': 'manual'})
            d['score'] += 2.0
            d['kind'] = rec.kind
            d['note'] = rec.note or ''
            if d['source'] == 'history':
                d['source'] = 'history+manual'
            d['qty'] = rec.qty or d['qty']
        # Category-level recommendations (e.g. every display gets a mount)
        if self.av_equipment_type_id:
            for rec in self.env['av.product.recommendation'].search(
                    [('equipment_type_id', '=', self.av_equipment_type_id.id), ('product_tmpl_id', '=', False)]):
                d = scores.setdefault(rec.recommended_tmpl_id.id, {'score': 0.0, 'sold': 0, 'seen': 0,
                                                                   'qty': rec.qty or 1, 'source': 'type'})
                d['score'] += 1.0
                d.setdefault('kind', rec.kind)
        exclude = set(exclude_ids or ())
        prods = self.browse([k for k in scores if k not in exclude]).exists().filtered('sale_ok')
        out = []
        for p in prods:
            d = scores[p.id]
            kind = d.get('kind') or ('labor' if p.type == 'service' else 'accessory')
            if kind == 'alternate':
                continue
            if d['sold']:
                why = _('sold together %s time(s)', d['sold'])
            elif d['seen']:
                why = _('quoted together %s time(s)', d['seen'])
            elif d['source'] == 'type':
                why = _('recommended for %s', self.av_equipment_type_id.name)
            else:
                why = d.get('note') or _('recommended')
            card = p._av_card()
            card.update(kind=kind, qty=d['qty'], why=why, rec_score=d['score'], source=d['source'])
            out.append(card)
        out.sort(key=lambda c: (-c['rec_score'], c['kind'] == 'labor', c['name']))
        return out[:limit]


class AvProductRecommendation(models.Model):
    _name = 'av.product.recommendation'
    _description = 'Recommended accessory / labor for a product'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    product_tmpl_id = fields.Many2one('product.template', string='When Quoting', ondelete='cascade', index=True)
    equipment_type_id = fields.Many2one('av.equipment.type', string='Or Any Product Of Type', ondelete='cascade')
    recommended_tmpl_id = fields.Many2one('product.template', string='Recommend', required=True, ondelete='cascade')
    kind = fields.Selection([('accessory', 'Accessory'), ('labor', 'Labor'), ('alternate', 'Alternate / Option')],
                            default='accessory', required=True)
    qty = fields.Float(string='Qty per Unit', default=1.0)
    note = fields.Char()

    _sql_constraints = [
        ('av_rec_target', 'CHECK(product_tmpl_id IS NOT NULL OR equipment_type_id IS NOT NULL)',
         'Pick a product or an equipment type.'),
    ]
