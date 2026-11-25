"""v1.9: existing AV quote lines get a system (Audio / Video / Network / Control / Lighting) from their
product's quote group or type where that is obvious; accessories and item labor follow their main line.
Everything else stays "no system" (shown under General). Rooms, prices and totals are not touched."""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.av_products.models.av_quote import FACTOR_KINDS
from odoo.addons.av_products.models.av_quote_system import guess_system_name

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'mail_notrack': True, 'tracking_disable': True, 'av_in_builder': True})
    quotes = env['sale.order'].search([('av_is_quote', '=', True)])
    assigned = total = 0
    for so in quotes:
        before = so.amount_untaxed
        lines = so.order_line.filtered(lambda l: not l.display_type and l.av_kind not in FACTOR_KINDS + ('section',))
        mains = lines.filtered(lambda l: not l.av_parent_line_id)
        order = mains.sorted(lambda l: (l.av_room_id.sequence, l.av_room_id.id or 0, l.av_sort, l.id))
        for i, line in enumerate(order):
            vals = {'av_sys_sort': (i + 1) * 10}
            if not line.av_system_id and line.av_kind != 'labor_manual':
                name = guess_system_name(line.product_id.product_tmpl_id)
                if name:
                    vals['av_system_id'] = so._av_system_by_name(name).id
            line.write(vals)
        for _depth in range(4):  # accessories of accessories too
            for child in lines - mains:
                if not child.av_system_id and child.av_parent_line_id.av_system_id:
                    child.av_system_id = child.av_parent_line_id.av_system_id
        total += len(lines)
        assigned += len(lines.filtered('av_system_id'))
        if abs(so.amount_untaxed - before) > 0.0049:
            _logger.warning('av_products 1.9: %s untaxed changed %.2f -> %.2f (unexpected)', so.name, before, so.amount_untaxed)
    _logger.info('av_products 1.9: %s of %s AV quote lines got a system on %s quotes', assigned, total, len(quotes))
