"""v1.7: lines that were unchecked also get every custom factor chip off; then the master
checkbox / factor lines are recomputed on open AV quotes (amounts should not change)."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'mail_notrack': True, 'tracking_disable': True, 'av_in_builder': True})
    cr.execute("""
        INSERT INTO av_line_factor_off_rel (line_id, factor_id)
        SELECT l.id, f.id FROM sale_order_line l JOIN av_quote_factor f ON f.order_id = l.order_id
         WHERE l.av_fx_extras IS NOT TRUE AND l.av_fx_labor IS NOT TRUE AND l.av_fx_shipping IS NOT TRUE
           AND l.av_kind IN ('equipment', 'accessory', 'custom')
        ON CONFLICT DO NOTHING""")
    lines = env['sale.order.line'].search([('order_id.av_is_quote', '=', True)])
    env.add_to_compute(lines._fields['av_include_factors'], lines)
    lines.flush_recordset()
    off = sum(1 for l in lines if not l.av_include_factors and l.av_kind in ('equipment', 'accessory', 'custom'))
    quotes = env['sale.order'].search([('av_is_quote', '=', True), ('state', 'in', ('draft', 'sent'))])
    changed = 0
    for so in quotes:
        before = so.amount_untaxed
        so._av_recompute_factors()
        if abs(so.amount_untaxed - before) > 0.0049:
            changed += 1
            _logger.warning('av_products 1.7: %s untaxed %.2f -> %.2f', so.name, before, so.amount_untaxed)
    _logger.info('av_products 1.7: chips set from "Include in factors" on %s lines (%s fully off); '
                 '%s open quotes recomputed, %s changed (expected 0)', len(lines), off, len(quotes), changed)
    _inbox_brand(env)


def _inbox_brand(env):
    """Price lists waiting for review whose rows are all one catalog brand get that brand in the header
    "Manufacturer (if whole file is one brand)". Only the header field is set: rows, ticks and matches
    are left exactly as they are (no re-match)."""
    Inbox = env['av.pricelist.inbox'].with_context(av_no_auto_queue=True)
    for inbox in Inbox.search([('state', '=', 'preview'), ('default_manufacturer_id', '=', False)]):
        lines = inbox.line_ids
        mfrs = lines.mapped('manufacturer_id')
        names = {(l.manufacturer or '').strip().casefold() for l in lines}
        if lines and len(mfrs) == 1 and all(l.manufacturer_id for l in lines) and len(names) == 1 \
                and mfrs.name.strip().casefold() in names:
            inbox.write({'default_manufacturer_id': mfrs.id})
            _logger.info('av_products 1.7: price list %s (%s rows): header brand set to %s',
                         inbox.display_name, len(lines), mfrs.name)

