# -*- coding: utf-8 -*-
"""v1.9 build-by-system: every quote line keeps a system (Audio, Video, Network, Control, Lighting, or a
custom one) next to its room. Lines can sit in a system with no room yet ("Unassigned") and get a room
later by drag & drop or a quick picker, so By Room / By Category / By System are three views of the
same lines and switching between them loses nothing."""
import re

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .av_quote import FACTOR_KINDS

SYSTEM_PRESETS = ['Audio', 'Video', 'Network', 'Control', 'Lighting']
# product quote group (category roll-up) -> default system name
GROUP_SYSTEM = {'audio': 'Audio', 'video': 'Video', 'network': 'Network', 'lighting': 'Lighting'}
CONTROL_RE = re.compile(r'\b(?:control(?:ler|s)?|touch ?panels?|touch ?screens?|keypads?|button panels?|crestron|amx|'
                        r'control4|c4|savant|automation|remotes?|ir blaster|room scheduler|q-sys core)\b', re.I)
SYSTEM_WORDS = re.compile(r'^\s*(?:the\s+)?(?P<n>.+?)\s+(?:system|systems|package|scope)\s*$', re.I)


class ResCompany(models.Model):
    _inherit = 'res.company'

    av_system_presets = fields.Char(
        string='System Presets', default=', '.join(SYSTEM_PRESETS),
        help='Comma separated systems every quote offers in the By System view (custom ones can be added per quote).')


class AvQuoteSystem(models.Model):
    _name = 'av.quote.system'
    _description = 'Quote System (Audio, Video, Network, ...)'
    _order = 'sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    line_ids = fields.One2many('sale.order.line', 'av_system_id', string='Lines')
    currency_id = fields.Many2one(related='order_id.currency_id')
    subtotal = fields.Monetary(compute='_compute_subtotal', currency_field='currency_id')

    @api.depends('line_ids.price_subtotal', 'line_ids.av_kind')
    def _compute_subtotal(self):
        for s in self:
            s.subtotal = sum(s.line_ids.filtered(lambda l: l.av_kind not in FACTOR_KINDS + ('section',)).mapped('price_subtotal'))


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    av_system_id = fields.Many2one('av.quote.system', string='System', ondelete='set null', index=True)
    av_sys_sort = fields.Integer(string='Order in System', default=10)


def _descendants(line):
    """Accessories of a line, and theirs (they always travel with their main line)."""
    out = line.env['sale.order.line']
    todo = line.av_child_line_ids
    while todo:
        todo = todo - out
        out |= todo
        todo = todo.mapped('av_child_line_ids')
    return out


def guess_system_name(tmpl):
    """Default system for a product, only where it is obvious (else False = no system yet)."""
    if not tmpl:
        return False
    g = tmpl.av_group
    if g in GROUP_SYSTEM:
        return GROUP_SYSTEM[g]
    hay = ' '.join(x or '' for x in (tmpl.av_equipment_type_id.name, tmpl.av_equipment_type_id.category_id.name,
                                     tmpl.categ_id.name if 'categ_id' in tmpl._fields else '', tmpl.name, tmpl.av_keywords))
    if CONTROL_RE.search(hay):
        return 'Control'
    return False


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    av_system_ids = fields.One2many('av.quote.system', 'order_id', string='Systems')
    av_pdf_grouping = fields.Selection(selection_add=[('system', 'By system')], ondelete={'system': 'set default'})

    # ------------------------------------------------------------------ helpers
    def _av_system_presets(self):
        self.ensure_one()
        presets = [p.strip() for p in (self.company_id.av_system_presets or '').split(',') if p.strip()]
        return presets or list(SYSTEM_PRESETS)

    def _system(self, system_id):
        s = self.av_system_ids.filtered(lambda r: r.id == int(system_id))
        if not s:
            raise UserError(_('That system is not on this quote.'))
        return s

    def _av_system_by_name(self, name, create=True):
        """Find a system by name ("audio", "Audio system", "AV control" -> Control); creates presets/custom on demand."""
        self.ensure_one()
        name = (name or '').strip()
        m = SYSTEM_WORDS.match(name)
        if m:
            name = m.group('n').strip()
        if not name:
            return self.env['av.quote.system']
        low = name.lower()
        for s in self.av_system_ids:
            if s.name.lower() == low:
                return s
        single = lambda w: w[:-1] if len(w) > 3 and w.endswith('s') else w
        for s in self.av_system_ids:
            if single(s.name.lower()) == single(low):
                return s
        if not create:
            return self.env['av.quote.system']
        preset = next((p for p in self._av_system_presets() if single(p.lower()) == single(low)), None)
        nice = preset or (name if any(c.isupper() for c in name) else name.title())
        return self.env['av.quote.system'].browse(self._avop_add_system(nice)['system_id'])

    def _av_system_label(self, name):
        """Display name a spoken system will get: the existing one, else the preset, else Title Case."""
        found = self._av_system_by_name(name, create=False)
        if found:
            return found.name
        name = (name or '').strip()
        m = SYSTEM_WORDS.match(name)
        if m:
            name = m.group('n').strip()
        single = lambda w: w[:-1] if len(w) > 3 and w.endswith('s') else w
        preset = next((p for p in self._av_system_presets() if single(p.lower()) == single(name.lower())), None)
        return preset or (name if any(c.isupper() for c in name) else name.title())

    def _av_is_system_name(self, name):
        """True when a spoken target means a system, not a room: 'audio system', or a system/preset name
        that is not also a room on this quote."""
        name = (name or '').strip()
        if not name:
            return False
        if SYSTEM_WORDS.match(name):
            return True
        if self._av_room_by_name(name, create=False):
            return False
        low = name.lower().rstrip('s')
        return any(s.name.lower().rstrip('s') == low for s in self.av_system_ids) or \
            any(p.lower().rstrip('s') == low for p in self._av_system_presets())

    def _av_guess_system(self, tmpl, parent=False):
        if parent:
            return parent.av_system_id
        n = guess_system_name(tmpl)
        return self._av_system_by_name(n) if n else self.env['av.quote.system']

    def _av_ensure_systems(self):
        for so in self:
            have = {s.name.lower() for s in so.av_system_ids}
            for p in so._av_system_presets():
                if p.lower() not in have:
                    so._avop_add_system(p)

    # ------------------------------------------------------------------ builder ops
    def _avop_add_system(self, name):
        name = (name or '').strip() or _('New System')
        if self.av_system_ids.filtered(lambda s: s.name.lower() == name.lower()):
            return {'system_id': self.av_system_ids.filtered(lambda s: s.name.lower() == name.lower())[:1].id}
        presets = [p.lower() for p in self._av_system_presets()]
        if name.lower() in presets:
            # presets keep their preset order even when created on demand; custom ones go last
            seq = (presets.index(name.lower()) + 1) * 10
        else:
            seq = max(self.av_system_ids.mapped('sequence') or [0]) + 10
            seq = max(seq, (len(presets) + 1) * 10)
        s = self.env['av.quote.system'].create({'order_id': self.id, 'name': name, 'sequence': seq})
        return {'system_id': s.id}

    def _avop_ensure_systems(self):
        self._av_ensure_systems()

    def _avop_rename_system(self, system_id, name):
        self._system(system_id).name = (name or '').strip() or _('System')

    def _avop_delete_system(self, system_id):
        """Lines stay on the quote (no system any more); only the heading goes."""
        s = self._system(system_id)
        s.line_ids.write({'av_system_id': False})
        s.unlink()

    def _avop_reorder_systems(self, system_ids):
        for i, sid in enumerate(system_ids):
            self._system(sid).sequence = (i + 1) * 10

    def _avop_reorder_system_lines(self, system_id, line_ids):
        """New order of the main lines in a system (system_id False = lines with no system).
        A line dragged in from another system moves there with its accessories."""
        system = self._system(system_id) if system_id else self.env['av.quote.system']
        for i, lid in enumerate(line_ids):
            line = self._line(lid)
            vals = {'av_sys_sort': (i + 1) * 10}
            if line.av_system_id != system:
                vals['av_system_id'] = system.id or False
                _descendants(line).write({'av_system_id': system.id or False})
            line.write(vals)

    def _avop_assign(self, line_ids, room_id=None, system_id=None, room_name=None, system_name=None,
                     unassign_room=False, no_system=False):
        """Bulk place lines (multi-select / room strip / quick picker). Accessories follow their parent.
        room_id False + unassign_room -> 'Unassigned'. Returns the room / system used."""
        lines = self.env['sale.order.line']
        for lid in line_ids or []:
            lines |= self._line(lid)
        # an accessory picked on its own moves with its parent: place the parent instead
        mains = lines.filtered(lambda l: not l.av_parent_line_id or l.av_parent_line_id not in lines)
        res = {}
        vals = {}
        if room_name:
            room = self._av_room_by_name(room_name)
            vals['av_room_id'] = room.id
        elif room_id:
            vals['av_room_id'] = self._room(room_id).id
        elif unassign_room:
            vals['av_room_id'] = False
        if system_name:
            vals['av_system_id'] = self._av_system_by_name(system_name).id
        elif system_id:
            vals['av_system_id'] = self._system(system_id).id
        elif no_system:
            vals['av_system_id'] = False
        if not vals:
            return res
        if 'av_room_id' in vals:
            target = self.env['av.quote.room'].browse(vals['av_room_id'])
            pool = target.line_ids if target else self.order_line.filtered(lambda l: not l.av_room_id)
            sort = max(pool.mapped('av_sort') or [0])
            res['room_id'] = vals['av_room_id']
        if 'av_system_id' in vals:
            target_s = self.env['av.quote.system'].browse(vals['av_system_id'])
            pool_s = target_s.line_ids if target_s else self.order_line.filtered(lambda l: not l.av_system_id)
            ssort = max(pool_s.mapped('av_sys_sort') or [0])
            res['system_id'] = vals['av_system_id']
        for line in mains.sorted(lambda l: (l.av_sort, l.id)):
            if line.av_parent_line_id and line.av_parent_line_id not in mains:
                # moving an accessory alone to another room / system detaches it
                main_vals = dict(vals, av_parent_line_id=False)
                if line.av_kind == 'accessory':
                    main_vals['av_kind'] = 'equipment'
            else:
                main_vals = dict(vals)
            if 'av_room_id' in vals and line.av_room_id.id != vals['av_room_id']:
                sort += 10
                main_vals['av_sort'] = sort
            if 'av_system_id' in vals and line.av_system_id.id != vals['av_system_id']:
                ssort += 10
                main_vals['av_sys_sort'] = ssort
            line.write(main_vals)
            _descendants(line).write(dict(vals))
        res['count'] = len(mains)
        return res

    # ------------------------------------------------------------------ quote copy keeps its own rooms / systems
    def copy(self, default=None):
        new_orders = super().copy(default)
        for old, new in zip(self, new_orders):
            if not (old.av_is_quote and new.av_is_quote):
                continue
            ctx = new.with_context(av_in_builder=True, mail_notrack=True)
            rmap = {r.id: r.copy({'order_id': new.id}).id for r in old.av_room_ids} if not new.av_room_ids else {}
            smap = {s.id: s.copy({'order_id': new.id}).id for s in old.av_system_ids}
            for nl in ctx.order_line:
                vals = {}
                if nl.av_room_id and nl.av_room_id.order_id != new and nl.av_room_id.id in rmap:
                    vals['av_room_id'] = rmap[nl.av_room_id.id]
                if nl.av_system_id and nl.av_system_id.id in smap:
                    vals['av_system_id'] = smap[nl.av_system_id.id]
                if vals:
                    nl.write(vals)
        return new_orders

    # ------------------------------------------------------------------ builder data
    def av_builder_data(self):
        data = super().av_builder_data()
        so = self
        lines = so.order_line.filtered(lambda l: not l.display_type and l.av_kind not in FACTOR_KINDS)
        by_id = {l.id: l for l in lines}
        for d in data['lines']:
            l = by_id.get(d['id'])
            d['system_id'] = l.av_system_id.id if l else False
            d['sys_sort'] = l.av_sys_sort if l else 0
        systems = []
        for s in so.av_system_ids.sorted(lambda r: (r.sequence, r.id)):
            sl = s.line_ids.filtered(lambda l: l.av_kind not in FACTOR_KINDS + ('section',))
            systems.append({'id': s.id, 'name': s.name, 'subtotal': sum(sl.mapped('price_subtotal')),
                            'count': len(sl), 'unassigned': len(sl.filtered(lambda l: not l.av_room_id))})
        loose = lines.filtered(lambda l: not l.av_room_id)
        nosys = lines.filtered(lambda l: not l.av_system_id)
        data['systems'] = systems
        data['system_presets'] = [p for p in so._av_system_presets() if p.lower() not in {s['name'].lower() for s in systems}]
        data['unassigned'] = {'count': len(loose), 'subtotal': sum(loose.mapped('price_subtotal'))}
        data['no_system'] = {'count': len(nosys), 'subtotal': sum(nosys.mapped('price_subtotal'))}
        return data

    def _avop_set_pdf(self, price_style=None, grouping=None):
        res = super()._avop_set_pdf(price_style=price_style, grouping=grouping if grouping != 'system' else None)
        if grouping == 'system':
            self.av_pdf_grouping = 'system'
        return res
