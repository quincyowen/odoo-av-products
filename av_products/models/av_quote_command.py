# -*- coding: utf-8 -*-
"""v1.4 quote dictation: "Add 2 LEA 1504D amps to the stage rack".

Text (typed or browser speech-to-text) -> rule-based parser (instant, no AI key) ->
resolved actions -> preview with Apply / Undo.  Anything the rules cannot read goes to
Grok Bot through the same file bridge as the price-list inbox (cmd_queue/ -> cmd_results/).
"""
import json
import logging
import os
import re
import secrets

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..tools.quote_command_parser import parse, guess_new_product, mpn_compact

_logger = logging.getLogger(__name__)


class AvQuoteCommand(models.Model):
    _name = 'av.quote.command'
    _description = 'Quote dictation command'
    _order = 'id desc'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    text = fields.Text(required=True)
    context_room_id = fields.Many2one('av.quote.room', ondelete='set null')
    context_system_id = fields.Many2one('av.quote.system', ondelete='set null')  # v1.9 By System view
    state = fields.Selection([
        ('preview', 'Preview'), ('queued', 'Grok Bot is reading'), ('applied', 'Applied'),
        ('undone', 'Undone'), ('dismissed', 'Dismissed'), ('error', 'Not understood'),
    ], default='preview', required=True)
    source = fields.Selection([('rules', 'Instant rules'), ('bot', 'Grok Bot')], default='rules')
    actions_json = fields.Text(default='[]')
    undo_json = fields.Text(default='[]')
    message = fields.Text()
    job_id = fields.Char(index=True, copy=False)
    unparsed = fields.Text()

    # ------------------------------------------------------------------ helpers
    def _actions(self):
        try:
            return json.loads(self.actions_json or '[]')
        except ValueError:
            return []

    def _set_actions(self, actions):
        self.actions_json = json.dumps(actions)

    def _builder_dict(self):
        self.ensure_one()
        return {
            'id': self.id, 'text': self.text, 'state': self.state, 'source': self.source,
            'message': self.message or '', 'actions': self._actions(),
            'unparsed': [u for u in (self.unparsed or '').split('\n') if u],
            'can_undo': self.state == 'applied',
            'can_apply': self.state == 'preview' and any(a.get('status') in ('ok', 'choose') and a.get('selected', True)
                                                         for a in self._actions()),
        }

    # ------------------------------------------------------------------ local run
    def _run_local(self, auto_apply=True):
        self.ensure_one()
        so = self.order_id
        current = self.context_room_id.name if self.context_room_id else False
        parsed = parse(self.text, current_room=current,
                       current_system=self.context_system_id.name if self.context_system_id else None)
        actions = self._resolve_intents(parsed['intents'])
        self.unparsed = '\n'.join(parsed['unparsed'])
        self._set_actions(actions)
        if parsed['unparsed'] or not actions:
            self._queue_to_bridge()
            return
        if auto_apply and all(a['status'] == 'ok' for a in actions):
            self._apply({})
        else:
            self.state = 'preview'

    # ------------------------------------------------------------------ resolution
    def _resolve_intents(self, intents):
        so = self.order_id
        Product = self.env['product.template']
        actions = []
        planned_rooms = {r.name.lower() for r in so.av_room_ids}
        last_room = self.context_room_id.name if self.context_room_id else False
        for it in intents:
            op = it['op']
            a = {'op': op, 'source': it.get('source', ''), 'selected': True, 'status': 'ok'}
            if op == 'set_system':
                continue
            if op in ('set_room', 'add_room'):
                room = so._av_room_by_name(it['room'], create=False)
                last_room = room.name if room else it['room']
                if op == 'add_room' or not room:
                    if not room and last_room.lower() not in planned_rooms:
                        planned_rooms.add(last_room.lower())
                        a.update(op='add_room', room=_nice(last_room),
                                 label=_('Create room "%s"', _nice(last_room)))
                        actions.append(a)
                continue
            if op == 'add':
                parent = False
                if it.get('maybe_accessory_of'):
                    lines = self._match_lines(it['maybe_accessory_of'], None)
                    if lines:
                        parent = lines[0]
                        it['room'] = parent.av_room_id.name
                        it.pop('system', None)
                # v1.9: "to the audio system" (or "to audio" when no room is called that) = a system
                sys_name = it.get('system') if not parent else False
                if not parent and not sys_name and it.get('room') and not it.get('room_from_context') \
                        and so._av_is_system_name(it['room']):
                    sys_name, it['room'] = it['room'], None
                explicit_room = it.get('room') if not it.get('room_from_context') else None
                unassigned = bool(sys_name) and not explicit_room and not parent
                sys_label = so._av_system_label(sys_name) if sys_name else False
                if sys_name:
                    a['system'] = sys_label
                if unassigned:
                    room = self.env['av.quote.room']
                    room_label = _('Unassigned')
                    a['unassigned'] = True
                    qty = it.get('qty') or 1
                    a.update(qty=qty, room=False, phrase=it['product'])
                else:
                    room_name = (explicit_room if sys_name else it.get('room')) or last_room
                    if not room_name:
                        rooms = so.av_room_ids.sorted(lambda r: (r.sequence, r.id))
                        room_name = rooms[-1].name if rooms else _('Main Room')
                    room = so._av_room_by_name(room_name, create=False)
                    room_label = room.name if room else _nice(room_name)
                if not parent and not unassigned:
                    last_room = room_label
                if not unassigned and not room and room_label.lower() not in planned_rooms:
                    planned_rooms.add(room_label.lower())
                    actions.append({'op': 'add_room', 'room': room_label, 'selected': True, 'status': 'ok',
                                    'source': it.get('source', ''), 'label': _('Create room "%s"', room_label)})
                qty = it.get('qty') or 1
                a.update(qty=qty, room=room_label if not unassigned else False, phrase=it['product'])
                where = (_('%(system)s (room: Unassigned)', system=sys_label) if unassigned else
                         ('%s · %s' % (room_label, sys_label) if sys_label else room_label))
                if parent:
                    a.update(parent_line_id=parent.id, parent_label=parent.product_id.product_tmpl_id.name)
                if it.get('product_tmpl_id'):
                    tmpl = Product.browse(int(it['product_tmpl_id'])).exists()
                    hits = [tmpl._av_card()] if tmpl else []
                    strict = bool(tmpl)
                else:
                    hits = Product.av_quote_search(it['product'], limit=6)
                    strict = bool(hits) and not hits[0]['partial']
                if not strict:
                    known = self.env['av.manufacturer'].search([]).mapped('name')
                    a.update(status='missing', new_product=guess_new_product(it['product'], known),
                             choices=[_choice(h) for h in hits[:4]],
                             label=_('Add %s × "%s" to %s (not in the catalog yet)', _q(qty), it['product'], where))
                    actions.append(a)
                    continue
                top = hits[0]
                a['product_tmpl_id'] = top['id']
                a['product_label'] = _label(top)
                if len(hits) > 1 and not it.get('product_tmpl_id') and (
                        _generic(it['product'], top) or (hits[1]['score'] > top['score'] * 0.75
                                                         and hits[1]['score'] > top['score'] - 15)):
                    a.update(status='choose', choices=[_choice(h) for h in hits[:5]])
                if it.get('supplier'):
                    vp = self._vendor_line(top['id'], it['supplier'])
                    if vp:
                        a.update(vendor_pricing_id=vp.id, supplier=vp.vendor_id.name)
                existing = False
                if room and not parent:
                    existing = room.line_ids.filtered(lambda l: l.product_id.product_tmpl_id.id == top['id']
                                                      and not l.av_parent_line_id)[:1]
                elif unassigned:
                    system = so._av_system_by_name(sys_name, create=False)
                    existing = system and so.order_line.filtered(
                        lambda l: not l.av_room_id and l.av_system_id == system and not l.av_parent_line_id
                        and l.product_id.product_tmpl_id.id == top['id'])[:1]
                if existing and a['status'] == 'ok':
                    new_qty = existing.product_uom_qty + qty
                    a.update(op='set_qty', line_id=existing.id, qty=new_qty,
                             label=_('%s in %s: qty %s → %s', a['product_label'], where,
                                     _q(existing.product_uom_qty), _q(new_qty)))
                else:
                    if parent:
                        a['label'] = _('Add %s × %s as accessory of %s', _q(qty), a['product_label'], a['parent_label'])
                    else:
                        a['label'] = _('Add %s × %s to %s', _q(qty), a['product_label'], where)
                    if a.get('supplier'):
                        a['label'] += _(' (from %s)', a['supplier'])
                actions.append(a)
                continue
            if op == 'factor_pct':
                field = {'extras': 'av_extras_pct', 'labor': 'av_labor_pct', 'shipping': 'av_shipping_pct'}[it['factor']]
                names = {'extras': _('Extras'), 'labor': _('Labor'), 'shipping': _('Shipping')}
                a.update(field=field, pct=float(it['pct']),
                         label=_('%(f)s factor %(old)s%% → %(new)s%%', f=names[it['factor']],
                                 old=_q(so[field]), new=_q(it['pct'])))
                actions.append(a)
                continue
            if op == 'labor':
                hours = float(it.get('hours') or 0.1)
                desc = it.get('description') or _('Labor')
                a.update(hours=hours, description=desc)
                target = it.get('target')
                parent = self._match_lines(target, None)[:1] if target else False
                if parent and parent.av_kind not in ('labor', 'labor_manual'):
                    a.update(parent_line_id=parent.id, room=parent.av_room_id.name,
                             label=_('%(h)s hr %(d)s for %(item)s (%(room)s) at %(rate)s/hr', h=_q(hours), d=desc.lower(),
                                     item=parent.product_id.product_tmpl_id.name, room=parent.av_room_id.name or '-',
                                     rate=_m(so.company_id.av_labor_rate)))
                elif it.get('system') and not target and not it.get('room'):
                    sys_label = so._av_system_label(it['system'])
                    a.update(system=sys_label, unassigned=True, room=False,
                             label=_('%(h)s hr %(d)s for the %(s)s system at %(rate)s/hr', h=_q(hours), d=desc.lower(),
                                     s=sys_label, rate=_m(so.company_id.av_labor_rate)))
                else:
                    room_name = target or it.get('room') or last_room
                    room = so._av_room_by_name(room_name, create=False) if room_name else False
                    if target and not room:
                        a.update(status='error', label=_('"%s" is not a line or room on this quote', target))
                        actions.append(a)
                        continue
                    if not room:
                        room = so.av_room_ids.sorted(lambda r: (r.sequence, r.id))[-1:]
                    a.update(room=room.name if room else _('Main Room'),
                             label=_('%(h)s hr %(d)s in %(room)s at %(rate)s/hr', h=_q(hours), d=desc.lower(),
                                     room=room.name if room else _('Main Room'), rate=_m(so.company_id.av_labor_rate)))
                actions.append(a)
                continue
            # ops on existing lines
            move_all = False
            if op == 'move' and it.get('product'):
                p0 = it['product']
                it['product'] = re.sub(r'^(?:all|both|every|each)\s+(?:of\s+)?(?:the\s+|our\s+)?', '', p0, flags=re.I)
                last = (it['product'].split() or [''])[-1].lower()
                # "move the amps" / "all the mics" = every matching line; "move the amp" = pick one
                move_all = it['product'] != p0 or (last.endswith('s') and not last.endswith('ss')
                                                   and not re.search(r'\d', last))
            lines = self._match_lines(it.get('product') or it.get('base') if op != 'option' else it['base'],
                                      it.get('room') if op not in ('move',) else None)
            target_name = it.get('base') if op == 'option' else it.get('product')
            if not lines:
                a.update(status='error', label=_('"%s" is not on this quote', target_name))
                actions.append(a)
                continue
            line = lines[0]
            a['line_id'] = line.id
            a['line_label'] = '%s (%s)' % (line.product_id.product_tmpl_id.name, line.av_room_id.name or '-')
            if op == 'move' and move_all and len(lines) > 1:
                mains = lines.filtered(lambda l: not l.av_parent_line_id or l.av_parent_line_id not in lines)
                a['line_ids'] = mains.ids
                a['line_label'] = _('%(n)s lines (%(names)s)', n=len(mains), names=', '.join(
                    '%s × %s' % (_q(l.product_uom_qty), l.product_id.product_tmpl_id.name) for l in mains[:4]) +
                    (', …' if len(mains) > 4 else ''))
            elif len(lines) > 1:
                a.update(status='choose', line_choices=[{'id': l.id, 'label': '%s × %s (%s)' % (
                    _q(l.product_uom_qty), l.product_id.product_tmpl_id.name, l.av_room_id.name or '-')} for l in lines])
            if op == 'remove':
                if it.get('qty') and it['qty'] < line.product_uom_qty:
                    a.update(op='set_qty', qty=line.product_uom_qty - it['qty'],
                             label=_('%s: qty %s → %s', a['line_label'], _q(line.product_uom_qty),
                                     _q(line.product_uom_qty - it['qty'])))
                else:
                    a['label'] = _('Remove %s', a['line_label'])
            elif op == 'set_qty':
                a.update(qty=it['qty'], label=_('%s: qty %s → %s', a['line_label'], _q(line.product_uom_qty), _q(it['qty'])))
            elif op == 'move':
                room_t, sys_t = it.get('room'), it.get('system')
                if room_t and not sys_t and so._av_is_system_name(room_t):
                    room_t, sys_t = None, room_t
                rn = False
                if it.get('unassign'):
                    a.update(unassign=True, room=False)
                elif room_t:
                    room = so._av_room_by_name(room_t, create=False)
                    rn = room.name if room else _nice(room_t)
                    if not room and rn.lower() not in planned_rooms:
                        planned_rooms.add(rn.lower())
                        actions.insert(len(actions), {'op': 'add_room', 'room': rn, 'selected': True, 'status': 'ok',
                                                      'source': it.get('source', ''), 'label': _('Create room "%s"', rn)})
                    a['room'] = rn
                sl = so._av_system_label(sys_t) if sys_t else False
                if sl:
                    a['system'] = sl
                dest = ' · '.join(x for x in (rn or (_('Unassigned') if it.get('unassign') else ''),
                                              (_('%s system', sl) if sl else '')) if x)
                if not dest:
                    a.update(status='error', label=_('Where should %s go?', a['line_label']))
                else:
                    a['label'] = _('Move %s to %s', a['line_label'], dest)
            elif op == 'supplier':
                vp = self._vendor_line(line.product_id.product_tmpl_id.id, it['supplier'])
                if not vp:
                    a.update(status='error', supplier=it['supplier'],
                             label=_('No "%s" price for %s yet. Use "+ Supplier" on the line to add it.',
                                     it['supplier'], line.product_id.product_tmpl_id.name))
                else:
                    a.update(vendor_pricing_id=vp.id, supplier=vp.vendor_id.name,
                             label=_('Buy %s from %s (cost %s → %s)', a['line_label'], vp.vendor_id.name,
                                     _m(line.av_cost), _m(vp.effective_cost)))
            elif op == 'discount':
                if it.get('amount') is not None:
                    a.update(mode='amount', value=it['amount'], label=_('$%s off %s', _m(it['amount']), a['line_label']))
                else:
                    a.update(mode='pct', value=it.get('pct') or 0, label=_('%s%% off %s', _q(it.get('pct') or 0), a['line_label']))
            elif op == 'price':
                a.update(price=it['price'], label=_('Sell %s at %s', a['line_label'], _m(it['price'])))
            elif op == 'factors':
                a.update(include=bool(it.get('include')), factors=it.get('factors') or [])
                names = {'extras': _('extras'), 'labor': _('labor'), 'shipping': _('shipping')}
                if a['factors']:
                    which = ', '.join(names.get(f, f) for f in a['factors'])
                    a['label'] = (_('Charge %(f)s on %(line)s', f=which, line=a['line_label']) if it.get('include')
                                  else _('No %(f)s on %(line)s', f=which, line=a['line_label']))
                else:
                    a['label'] = (_('Include %s in factors', a['line_label']) if it.get('include')
                                  else _('Exclude %s from factors (sold at its own price)', a['line_label']))
            elif op == 'option':
                hits = Product.av_quote_search(it['product'], limit=5) if not it.get('product_tmpl_id') \
                    else [Product.browse(int(it['product_tmpl_id']))._av_card()]
                if not hits or hits[0].get('partial'):
                    known = self.env['av.manufacturer'].search([]).mapped('name')
                    a.update(status='missing', new_product=guess_new_product(it['product'], known),
                             label=_('Option "%s" for %s (not in the catalog yet)', it['product'], a['line_label']))
                else:
                    a.update(product_tmpl_id=hits[0]['id'], product_label=_label(hits[0]),
                             label=_('Offer %s as an option for %s', _label(hits[0]), a['line_label']))
                    if len(hits) > 1 and hits[1]['score'] > hits[0]['score'] * 0.75 and a['status'] == 'ok':
                        a.update(status='choose', choices=[_choice(h) for h in hits[:5]])
            actions.append(a)
        return actions

    def _match_lines(self, phrase, room_name):
        so = self.order_id
        lines = so.order_line.filtered(lambda l: not l.display_type and l.av_kind not in
                                       ('factor_extras', 'factor_labor', 'factor_shipping', 'factor_custom', 'section'))
        if room_name:
            room = so._av_room_by_name(room_name, create=False)
            if room:
                lines = lines.filtered(lambda l: l.av_room_id == room)
        if not phrase or not lines:
            return self.env['sale.order.line']
        hits = self.env['product.template'].av_quote_search(phrase, limit=30)
        ids = [h['id'] for h in hits if not h['partial']]
        matched = lines.filtered(lambda l: l.product_id.product_tmpl_id.id in ids)
        if not matched:
            low = phrase.lower()
            matched = lines.filtered(lambda l: low in (l.name or '').lower())
        order = {pid: i for i, pid in enumerate(ids)}
        return matched.sorted(lambda l: (order.get(l.product_id.product_tmpl_id.id, 99), l.sequence))

    def _vendor_line(self, tmpl_id, supplier):
        sup = (supplier or '').strip().lower()
        lines = self.env['av.vendor.pricing'].search([('product_template_id', '=', int(tmpl_id)), ('active', '=', True)])
        for l in lines:
            if (l.vendor_id.name or '').lower() == sup:
                return l
        for l in lines:
            n = (l.vendor_id.name or '').lower()
            if sup and (sup in n or n in sup):
                return l
        return self.env['av.vendor.pricing']

    def _resolve_created(self, index, tmpl):
        """Inline-created product for a 'missing' action: plug it in and re-check."""
        actions = self._actions()
        if 0 <= index < len(actions):
            a = actions[index]
            a.update(product_tmpl_id=tmpl.id, product_label=_label(tmpl._av_card()), status='ok', selected=True)
            if a['op'] == 'option':
                a['label'] = _('Offer %s as an option for %s', a['product_label'], a.get('line_label', ''))
            else:
                a['label'] = _('Add %s × %s to %s', _q(a.get('qty') or 1), a['product_label'], a.get('room') or '')
            self._set_actions(actions)

    # ------------------------------------------------------------------ apply / undo
    def _apply(self, choices):
        self.ensure_one()
        so = self.order_id
        if self.state not in ('preview',):
            raise UserError(_('This command was already applied or dismissed.'))
        actions = self._actions()
        undo = []
        applied = 0
        for idx, a in enumerate(actions):
            key = str(idx)
            if key in choices:
                ch = choices[key]
                if ch in (False, None, 'skip'):
                    a['selected'] = False
                elif a.get('line_choices'):
                    a['line_id'] = int(ch)
                    a['status'] = 'ok'
                else:
                    a['product_tmpl_id'] = int(ch)
                    a['status'] = 'ok'
            if not a.get('selected', True) or a['status'] not in ('ok', 'choose'):
                continue
            op = a['op']
            if op == 'add_room':
                room = so._av_room_by_name(a['room'], create=False)
                if not room:
                    room = self.env['av.quote.room'].browse(so._avop_add_room(a['room'])['room_id'])
                    undo.append({'op': 'delete_room', 'room_id': room.id})
            elif op == 'add':
                if a.get('unassigned') or a.get('parent_line_id') and not a.get('room'):
                    room = self.env['av.quote.room']
                else:
                    room = so._av_room_by_name(a['room'])
                if room and not any(u.get('room_id') == room.id for u in undo if u['op'] == 'delete_room') and \
                        room.create_date and room.create_date >= self.create_date:
                    undo.append({'op': 'delete_room', 'room_id': room.id})
                system = self._system_for_apply(a, undo) if not a.get('parent_line_id') else False
                res = so._avop_add_product(a['product_tmpl_id'], room_id=room.id or False, qty=a.get('qty') or 1,
                                           parent_id=a.get('parent_line_id') or False,
                                           vendor_pricing_id=a.get('vendor_pricing_id') or False,
                                           system_id=system.id if system else False,
                                           unassigned=bool(a.get('unassigned')))
                undo.append({'op': 'delete_line', 'line_id': res['line_id']})
            elif op == 'factor_pct':
                undo.append({'op': 'set_order', 'vals': {a['field']: so[a['field']]}})
                so._avop_set_factors(**{a['field'].replace('av_', ''): a['pct']})
            elif op == 'labor':
                room = so._av_room_by_name(a['room']) if a.get('room') and not a.get('parent_line_id') else False
                system = self._system_for_apply(a, undo) if a.get('unassigned') else False
                res = so._avop_add_manual_labor(hours=a['hours'], description=a['description'],
                                                parent_id=a.get('parent_line_id') or False,
                                                room_id=room.id if room else False,
                                                system_id=system.id if system else False)
                undo.append({'op': 'delete_line', 'line_id': res['line_id']})
            elif op == 'move' and (a.get('line_ids') or a.get('system') or a.get('unassign')):
                ids = a.get('line_ids') or [a.get('line_id')]
                lines = so.order_line.filtered(lambda l: l.id in ids)
                if not lines:
                    a['status'] = 'error'
                    continue
                for l in lines | lines.av_child_line_ids:
                    undo.append({'op': 'set_line', 'line_id': l.id, 'vals': {
                        'av_room_id': l.av_room_id.id or False, 'av_system_id': l.av_system_id.id or False,
                        'av_parent_line_id': l.av_parent_line_id.id or False, 'av_kind': l.av_kind,
                        'av_sort': l.av_sort, 'av_sys_sort': l.av_sys_sort}})
                system = self._system_for_apply(a, undo) if a.get('system') else False
                so._avop_assign(lines.ids, room_name=a.get('room') or None,
                                system_id=system.id if system else None, unassign_room=bool(a.get('unassign')))
            elif op in ('set_qty', 'remove', 'move', 'supplier', 'discount', 'price', 'option', 'factors'):
                line = so.order_line.filtered(lambda l: l.id == a.get('line_id'))
                if not line:
                    a['status'] = 'error'
                    continue
                if op == 'set_qty':
                    undo.append({'op': 'set_line', 'line_id': line.id, 'vals': {'product_uom_qty': line.product_uom_qty}})
                    so._avop_update_line(line.id, qty=a['qty'])
                elif op == 'remove':
                    undo.append({'op': 'recreate', 'lines': [_snapshot(l) for l in (line | line.av_child_line_ids)]})
                    so._avop_delete_line(line.id)
                elif op == 'move':
                    room = so._av_room_by_name(a['room'])
                    undo.append({'op': 'set_line', 'line_id': line.id, 'vals': {
                        'av_room_id': line.av_room_id.id, 'av_parent_line_id': line.av_parent_line_id.id or False,
                        'av_sort': line.av_sort}, 'children_room': line.av_room_id.id})
                    so._avop_move_line(line.id, room.id)
                elif op == 'supplier':
                    undo.append({'op': 'set_line', 'line_id': line.id, 'vals': {
                        'av_vendor_pricing_id': line.av_vendor_pricing_id.id or False, 'av_cost': line.av_cost,
                        'av_msrp': line.av_msrp, 'av_map': line.av_map}})
                    so._avop_update_line(line.id, vendor_pricing_id=a['vendor_pricing_id'])
                elif op in ('discount', 'price'):
                    undo.append({'op': 'set_line', 'line_id': line.id, 'vals': {
                        'price_unit': line.price_unit, 'discount': line.discount,
                        'av_discount_mode': line.av_discount_mode, 'av_discount_amount': line.av_discount_amount}})
                    if op == 'discount':
                        so._avop_update_line(line.id, discount_mode=a['mode'], discount_value=a['value'])
                    else:
                        so._avop_update_line(line.id, price_unit=a['price'])
                elif op == 'factors':
                    undo.append({'op': 'set_line', 'line_id': line.id, 'vals': {
                        'av_fx_extras': line.av_fx_extras, 'av_fx_labor': line.av_fx_labor,
                        'av_fx_shipping': line.av_fx_shipping,
                        'av_fx_off_factor_ids': [(6, 0, line.av_fx_off_factor_ids.ids)]}})
                    if a.get('factors'):
                        so._avop_update_line(line.id, fx={f: a['include'] for f in a['factors']})
                    else:
                        so._avop_update_line(line.id, include_factors=a['include'])
                elif op == 'option':
                    res = so._avop_add_alternate(line.id, a['product_tmpl_id'])
                    undo.append({'op': 'delete_alternate', 'alternate_id': res['alternate_id']})
            else:
                continue
            applied += 1
            a['done'] = True
        self._set_actions(actions)
        self.undo_json = json.dumps(undo)
        self.state = 'applied' if applied else 'preview'
        self.message = _('%s change(s) applied.', applied) if applied else _('Nothing to apply yet.')

    def _undo(self):
        self.ensure_one()
        so = self.order_id
        if self.state != 'applied':
            raise UserError(_('Only an applied command can be undone.'))
        undo = json.loads(self.undo_json or '[]')
        Line = self.env['sale.order.line']
        for u in reversed(undo):
            if u['op'] == 'delete_line':
                line = Line.browse(u['line_id']).exists()
                if line and line.order_id == so:
                    (line | line.av_child_line_ids).unlink()
            elif u['op'] == 'delete_room':
                room = self.env['av.quote.room'].browse(u['room_id']).exists()
                if room and not room.line_ids.filtered(lambda l: l.av_kind != 'section'):
                    room.line_ids.unlink()
                    room.unlink()
            elif u['op'] == 'delete_system':
                system = self.env['av.quote.system'].browse(u['system_id']).exists()
                if system and not system.line_ids:
                    system.unlink()
            elif u['op'] == 'set_order':
                so.write(u['vals'])
            elif u['op'] == 'delete_alternate':
                self.env['av.quote.alternate'].browse(u['alternate_id']).exists().unlink()
            elif u['op'] == 'set_line':
                line = Line.browse(u['line_id']).exists()
                if line:
                    vals = dict(u['vals'])
                    price = vals.pop('price_unit', None)
                    line.write(vals)
                    if price is not None:
                        line.price_unit = price
                    if u.get('children_room'):
                        line.av_child_line_ids.write({'av_room_id': u['children_room']})
                    if 'product_uom_qty' in vals and line.av_discount_mode == 'amount':
                        line._av_set_discount('amount', line.av_discount_amount)
            elif u['op'] == 'recreate':
                id_map = {}
                for snap in u['lines']:
                    vals = dict(snap['vals'])
                    if vals.get('av_fx_off_factor_ids'):
                        vals['av_fx_off_factor_ids'] = [(6, 0, so.av_factor_ids.filtered(
                            lambda f: f.id in vals['av_fx_off_factor_ids'][0][2]).ids)]
                    if snap.get('parent_old_id'):
                        vals['av_parent_line_id'] = id_map.get(snap['parent_old_id'], False)
                    if vals.get('av_room_id') and not self.env['av.quote.room'].browse(vals['av_room_id']).exists():
                        vals['av_room_id'] = so._av_room_by_name(snap.get('room_name') or _('Main Room')).id
                    if vals.get('av_system_id') and not self.env['av.quote.system'].browse(vals['av_system_id']).exists():
                        vals['av_system_id'] = False
                    price = vals.pop('price_unit')
                    discount = vals.pop('discount')
                    line = Line.create(dict(vals, order_id=so.id))
                    line.write({'price_unit': price, 'discount': discount})
                    for alt in snap.get('alternates', []):
                        self.env['av.quote.alternate'].create(dict(alt, line_id=line.id))
                    id_map[snap['old_id']] = line.id
        self.state = 'undone'
        self.message = _('Undone.')

    def _system_for_apply(self, a, undo):
        """System named on an action (created on demand; Undo removes it again if it was new and is empty)."""
        if not a.get('system'):
            return self.env['av.quote.system']
        so = self.order_id
        existed = so._av_system_by_name(a['system'], create=False)
        system = existed or so._av_system_by_name(a['system'])
        if not existed and not any(u.get('system_id') == system.id for u in undo if u['op'] == 'delete_system'):
            undo.append({'op': 'delete_system', 'system_id': system.id})
        return system

    # ------------------------------------------------------------------ Grok Bot bridge
    def _bridge_root(self):
        return self.env['av.pricelist.inbox']._bridge_dir()

    def _queue_to_bridge(self, force=False):
        self.ensure_one()
        so = self.order_id
        Inbox = self.env['av.pricelist.inbox']
        root = self._bridge_root()
        qdir = Inbox._ensure_dir(os.path.join(root, 'cmd_queue'))
        Inbox._ensure_dir(os.path.join(root, 'cmd_results'))
        Inbox._ensure_dir(os.path.join(root, 'cmd_archive'))
        self.job_id = '%s-cmd-%s-%s' % (self.env.cr.dbname, self.id, secrets.token_hex(4))
        phrases = (self.unparsed or '').split('\n') if not force else [self.text]
        candidates = {}
        for ph in [p for p in phrases if p] + [self.text]:
            for h in self.env['product.template'].av_quote_search(ph, limit=12):
                candidates[h['id']] = {k: h[k] for k in ('id', 'name', 'brand', 'mpn', 'kind', 'category', 'vendor')}
        lines = so.order_line.filtered(lambda l: not l.display_type and l.av_kind not in
                                       ('factor_extras', 'factor_labor', 'factor_shipping', 'factor_custom', 'section'))
        payload = {
            'version': 1, 'kind': 'quote_command', 'job_id': self.job_id, 'db': self.env.cr.dbname,
            'order_id': so.id, 'order': so.name, 'command_id': self.id, 'text': self.text,
            'unparsed': [p for p in phrases if p],
            'local_intents': self._actions(),
            'current_room': self.context_room_id.name or '',
            'current_system': self.context_system_id.name or '',
            'rooms': so.av_room_ids.mapped('name'),
            'systems': so.av_system_ids.mapped('name') or so._av_system_presets(),
            'lines': [{'id': l.id, 'room': l.av_room_id.name or '', 'system': l.av_system_id.name or '', 'product_tmpl_id': l.product_id.product_tmpl_id.id,
                       'name': l.product_id.product_tmpl_id.name, 'brand': l.product_id.product_tmpl_id.av_manufacturer_id.name or '',
                       'mpn': l.product_id.product_tmpl_id.av_mpn or '', 'qty': l.product_uom_qty} for l in lines],
            'candidates': list(candidates.values()),
            'known_vendors': self.env['res.partner'].search([('supplier_rank', '>', 0)], limit=300).mapped('name'),
            'known_brands': self.env['av.manufacturer'].search([]).mapped('name'),
            'created': fields.Datetime.to_string(fields.Datetime.now()),
            'reply_format': {'intents': '[{op, qty, product, product_tmpl_id?, room, system, unassign, supplier, base, pct, amount, price}]',
                             'notes': 'text shown to the user'},
        }
        tmp = os.path.join(qdir, '.tmp-%s.json' % self.job_id)
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, indent=1)
        try:
            os.chmod(tmp, 0o666)
        except OSError:
            pass
        os.rename(tmp, os.path.join(qdir, '%s.json' % self.job_id))
        self.write({'state': 'queued', 'source': 'bot',
                    'message': _('Grok Bot is taking a closer look at: %s', ' / '.join(p for p in phrases if p))})

    def _collect_bridge_result(self):
        root = self._bridge_root()
        rdir = os.path.join(root, 'cmd_results')
        adir = os.path.join(root, 'cmd_archive')
        for cmd in self.filtered(lambda c: c.state == 'queued' and c.job_id):
            path = os.path.join(rdir, cmd.job_id + '.json')
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding='utf-8') as fh:
                    result = json.load(fh)
            except (OSError, ValueError) as exc:
                _logger.warning('Bad command result %s: %s', path, exc)
                continue
            intents = result.get('intents') or []
            actions = cmd._resolve_intents(intents) if intents else []
            cmd._set_actions(actions)
            cmd.unparsed = '\n'.join(result.get('unparsed') or [])
            cmd.message = result.get('notes') or (_('Grok Bot read this as %s change(s).', len(actions)) if actions
                                                  else _('Grok Bot could not turn this into changes.'))
            cmd.state = 'preview' if actions else 'error'
            try:
                os.makedirs(adir, exist_ok=True)
                os.replace(path, os.path.join(adir, os.path.basename(path)))
            except OSError:
                pass

    @api.model
    def _cron_collect(self):
        self.search([('state', '=', 'queued')])._collect_bridge_result()


def _generic(phrase, top):
    """True when the phrase names no model number of the top hit ("a vocal mic", "Shure"):
    several catalog items fit, so the user picks (best guess pre-selected)."""
    top_mpn = mpn_compact(top.get('mpn'))
    for tok in re.findall(r'[A-Za-z0-9][A-Za-z0-9\-/.]*', phrase or ''):
        c = mpn_compact(tok)
        if re.search(r'\d', c) and top_mpn and len(c) >= 2 and (c in top_mpn or top_mpn in c):
            return False
    return True


def _nice(name):
    name = (name or '').strip()
    return name if any(c.isupper() for c in name) else name.title()


def _q(v):
    return ('%g' % v) if isinstance(v, (int, float)) else str(v)


def _m(v):
    return '%.2f' % (v or 0.0)


def _label(card):
    bits = [card.get('brand'), card.get('mpn')]
    lab = ' '.join(b for b in bits if b)
    name = card.get('name') or ''
    if lab and lab.lower() not in name.lower():
        return '%s (%s)' % (name, lab)
    return name or lab


def _choice(card):
    return {'id': card['id'], 'label': _label(card), 'cost': card.get('cost'), 'msrp': card.get('msrp'),
            'kind': card.get('kind')}


def _snapshot(line):
    return {
        'old_id': line.id,
        'parent_old_id': line.av_parent_line_id.id or False,
        'room_name': line.av_room_id.name,
        'vals': {
            'product_id': line.product_id.id, 'product_uom_qty': line.product_uom_qty, 'name': line.name,
            'av_room_id': line.av_room_id.id or False, 'av_kind': line.av_kind, 'av_sort': line.av_sort,
            'av_system_id': line.av_system_id.id or False, 'av_sys_sort': line.av_sys_sort,
            'av_vendor_pricing_id': line.av_vendor_pricing_id.id or False, 'av_cost': line.av_cost,
            'av_msrp': line.av_msrp, 'av_map': line.av_map, 'av_hours': line.av_hours, 'av_fx_extras': line.av_fx_extras, 'av_fx_labor': line.av_fx_labor,
            'av_fx_shipping': line.av_fx_shipping, 'av_fx_off_factor_ids': [(6, 0, line.av_fx_off_factor_ids.ids)],
            'av_discount_mode': line.av_discount_mode, 'av_discount_amount': line.av_discount_amount,
            'price_unit': line.price_unit, 'discount': line.discount,
        },
        'alternates': [{'product_tmpl_id': a.product_tmpl_id.id, 'vendor_pricing_id': a.vendor_pricing_id.id or False,
                        'cost': a.cost, 'msrp': a.msrp, 'map_price': a.map_price, 'price_unit': a.price_unit,
                        'discount': a.discount, 'name': a.name, 'sequence': a.sequence} for a in line.av_alternate_ids],
    }
