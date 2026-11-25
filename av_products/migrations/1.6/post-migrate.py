"""v1.6: shipping factor base becomes (major equipment + extras), like labor; never labor.

Confirmed formulas (Judson, 2026-11-20), on lines with "Include in factors" checked:
    extras   = 15% x major equipment
    labor    = 35% x (major equipment + extras)
    shipping =  3% x (major equipment + extras)
Company defaults are set to 15 / 35 / 3. Per-quote percentages that were deliberately changed
stay as they are (they are adjustable per quote); every open AV quote (draft / sent) is
recomputed with the new base. Confirmed orders are not repriced.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'mail_notrack': True, 'tracking_disable': True, 'av_in_builder': True})
    env['res.company'].search([]).write({'av_extras_pct': 15.0, 'av_labor_pct': 35.0, 'av_shipping_pct': 3.0})
    quotes = env['sale.order'].search([('av_is_quote', '=', True), ('state', 'in', ('draft', 'sent'))])
    changed = 0
    for so in quotes:
        before = so.amount_untaxed
        so._av_recompute_factors()
        if abs(so.amount_untaxed - before) > 0.0049:
            changed += 1
            _logger.info('av_products 1.6: %s untaxed %.2f -> %.2f (shipping now on equipment + extras)',
                         so.name, before, so.amount_untaxed)
    _logger.info('av_products 1.6: company factor defaults 15/35/3; recomputed %s open AV quotes, %s changed',
                 len(quotes), changed)
