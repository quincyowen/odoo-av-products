""""Import Price List" drop inbox.

The user drops any price list as-is (PDF, Excel, CSV, e-mail) on one screen.
Odoo never calls an outside AI service and holds no API keys: it writes a job
into a small file "bridge" folder under the Odoo data directory.  The Grok Bot
assistant polls that folder over SSH, reads / maps the file and writes a result
file back; Odoo picks results up (cron every minute, or the Refresh button) and
shows editable preview lines.  Approve hands the reviewed lines to the shared
intake engine ``av.vendor.price.intake.upsert_rows``.

Bridge layout (``<data_dir>/av_pricelist_bridge``):
    queue/<job_id>/job.json + the dropped files   (written by Odoo)
    results/<job_id>.json                          (written by the processor)
    archive/                                       (processed jobs, purged after 14 days)
"""
import base64
import json
import logging
import os
import re
import secrets
import shutil
import time

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import config

from ..tools.price_list_parser import STOCK_STATUS_VALUES, clean, mpn_key

_logger = logging.getLogger(__name__)

BRIDGE_PARAM = 'av_products.pricelist_bridge_dir'
LINE_TARGETS = (
    'manufacturer', 'mpn', 'vendor_sku', 'product_name', 'description',
    'dealer_cost', 'prompt_pay_cost', 'map_price', 'msrp', 'qty_on_hand',
    'stock_status', 'availability', 'lead_time_days', 'moq', 'vendor_url', 'notes',
)
FLOAT_TARGETS = ('dealer_cost', 'prompt_pay_cost', 'map_price', 'msrp')
INT_TARGETS = ('lead_time_days', 'moq')


def _s(value):
    """clean() that treats Odoo's False (empty field) as blank."""
    return '' if value is None or value is False else clean(value)


def _pct(value):
    """Confidence may come as 0-1 or 0-100."""
    value = _to_float(value)
    return value * 100.0 if value <= 1 else min(value, 100.0)


def _to_float(value):
    if value in (None, '', False):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r'[^0-9.\-]', '', str(value))
    try:
        return float(text) if text not in ('', '.', '-') else 0.0
    except ValueError:
        return 0.0


class AvPricelistInbox(models.Model):
    _name = 'av.pricelist.inbox'
    _description = 'AV Price List Inbox (drop & import)'
    _order = 'id desc'

    name = fields.Char(string='Price List', default=lambda self: _('New price list'), required=True)
    state = fields.Selection(
        [('draft', 'Waiting for File'),
         ('queued', 'Queued for Grok Bot'),
         ('parsed', 'Read by Grok Bot'),
         ('preview', 'Ready to Review'),
         ('done', 'Imported'),
         ('error', 'Needs Attention')],
        default='draft', required=True, index=True, copy=False,
    )
    attachment_ids = fields.Many2many(
        'ir.attachment', 'av_pricelist_inbox_attachment_rel', 'inbox_id', 'attachment_id',
        string='Drop price list files here', copy=False,
        help='PDF, Excel, CSV, saved e-mails (.eml) or text. No reformatting needed.')
    pasted_text = fields.Text(
        string='Or paste e-mail / text',
        help='Paste a dealer e-mail or any text with part numbers and prices.')
    vendor_id = fields.Many2one(
        'res.partner', string='Vendor', index=True,
        help='Optional. Grok Bot guesses it from the file when left blank.')
    vendor_guess = fields.Char(string='Vendor (guessed)', readonly=True, copy=False)
    profile_id = fields.Many2one(
        'av.vendor.import.profile', string='Import Profile',
        domain="[('vendor_id', '=', vendor_id)]",
        help='Optional. When the vendor has a profile its column mapping is used first.')
    default_manufacturer_id = fields.Many2one(
        'av.manufacturer', string='Manufacturer (if whole file is one brand)')
    manufacturer_guess = fields.Char(string='Manufacturer (guessed)', readonly=True, copy=False)
    create_new_products = fields.Boolean(
        string='Add New Products to Catalog', default=True,
        help='Include rows whose part is not in the catalog yet (they are created on Approve).')

    job_id = fields.Char(string='Job', readonly=True, copy=False, index=True)
    queued_date = fields.Datetime(readonly=True, copy=False)
    processed_date = fields.Datetime(string='Read On', readonly=True, copy=False)
    done_date = fields.Datetime(string='Imported On', readonly=True, copy=False)
    parser = fields.Char(string='Read With', readonly=True, copy=False)
    confidence = fields.Float(string='Mapping Confidence %', readonly=True, copy=False, digits=(16, 0))
    column_map_text = fields.Text(string='Column Mapping Used', readonly=True, copy=False)
    notes = fields.Text(string='Notes from Grok Bot', readonly=True, copy=False)
    log = fields.Text(string='Log', readonly=True, copy=False)
    result_text = fields.Text(string='Import Result', readonly=True, copy=False)

    bot_status = fields.Char(string='Grok Bot Status', readonly=True, copy=False,
                             help='Set while Grok Bot looks at a hard file by hand.')
    brand_missing_count = fields.Integer(compute='_compute_counts', string='Rows Missing a Brand')
    review_count = fields.Integer(compute='_compute_counts', string='Rows to Review')
    line_ids = fields.One2many('av.pricelist.inbox.line', 'inbox_id', string='Preview Lines', copy=False)
    line_count = fields.Integer(compute='_compute_counts', string='Rows')
    matched_count = fields.Integer(compute='_compute_counts', string='Matched')
    new_count = fields.Integer(compute='_compute_counts', string='New Products')
    ambiguous_count = fields.Integer(compute='_compute_counts', string='Need a Look')
    included_count = fields.Integer(compute='_compute_counts', string='Will Import')
    price_change_count = fields.Integer(compute='_compute_counts', string='Price Changes')
    # v1.10.2: bottom action bar
    reviewed_count = fields.Integer(compute='_compute_counts', string='Reviewed',
                                    help='Flagged rows you already answered (Import or Skip).')
    still_look_count = fields.Integer(compute='_compute_counts', string='Still Need a Look',
                                      help='Flagged rows nobody answered yet. They stay out unless ticked.')
    approval_block = fields.Char(compute='_compute_approval_block', string='Why approval is blocked')
    approval_block_kind = fields.Selection(
        [('vendor', 'No vendor'), ('ambiguous', 'Ticked rows match several products'), ('none', 'Nothing ticked')],
        compute='_compute_approval_block')
    preview_filter = fields.Selection(
        [('all', 'All rows'), ('look', 'Need a look'), ('new', 'New products'), ('matched', 'Matched'),
         ('include', 'Will import'), ('price', 'Price changes')],
        string='Show', default='all', copy=False)
    preview_line_ids = fields.Many2many(
        'av.pricelist.inbox.line', compute='_compute_preview_lines', inverse='_inverse_preview_lines',
        string='Preview', help='The preview rows, filtered by the chip you clicked above.')
    preview_shown_count = fields.Integer(compute='_compute_preview_lines', string='Rows Shown')

    PREVIEW_FILTERS = {
        'look': lambda l: l.needs_review or l.match_status in ('ambiguous', 'invalid'),
        'new': lambda l: l.match_status == 'new',
        'matched': lambda l: l.match_status == 'matched',
        'include': lambda l: l.include,
        'price': lambda l: bool(l.cost_change),
    }

    @api.depends('preview_filter', 'line_ids', 'line_ids.include', 'line_ids.match_status', 'line_ids.needs_review',
                 'line_ids.cost_change', 'line_ids.review_rank', 'line_ids.sequence')
    def _compute_preview_lines(self):
        for inbox in self:
            lines = inbox.line_ids.sorted(lambda l: (l.review_rank, l.sequence, l.id))
            pred = self.PREVIEW_FILTERS.get(inbox.preview_filter or 'all')
            if pred:
                lines = lines.filtered(pred)
            inbox.preview_line_ids = lines
            inbox.preview_shown_count = len(lines)

    def _inverse_preview_lines(self):
        pass  # edits on the rows are written to the rows themselves; the filter never deletes rows

    def action_preview_filter(self):
        key = self.env.context.get('av_filter') or 'all'
        for inbox in self:
            new = key
            if key == inbox.preview_filter and not self.env.context.get('av_filter_force'):
                new = 'all'  # clicking the active chip shows all again (the banner button always filters)
            inbox.with_context(av_no_auto_queue=True).write({'preview_filter': new})
        return True

    # ------------------------------------------------------------------ computes
    @api.depends('line_ids.match_status', 'line_ids.include', 'line_ids.cost_change',
                 'line_ids.manufacturer', 'line_ids.manufacturer_id', 'line_ids.needs_review', 'default_manufacturer_id',
                 'line_ids.reviewed')
    def _compute_counts(self):
        for inbox in self:
            lines = inbox.line_ids
            inbox.brand_missing_count = len(lines.filtered(
                lambda l: not _s(l.manufacturer) and not l.manufacturer_id and not inbox.default_manufacturer_id))
            inbox.review_count = len(lines.filtered('needs_review'))
            inbox.line_count = len(lines)
            inbox.matched_count = len(lines.filtered(lambda l: l.match_status == 'matched'))
            inbox.new_count = len(lines.filtered(lambda l: l.match_status == 'new'))
            inbox.ambiguous_count = len(lines.filtered(lambda l: l.needs_review or l.match_status in ('ambiguous', 'invalid')))
            inbox.included_count = len(lines.filtered('include'))
            inbox.price_change_count = len(lines.filtered(lambda l: l.cost_change))
            flagged = lines.filtered(lambda l: l.needs_review or l.match_status in ('ambiguous', 'invalid'))
            inbox.reviewed_count = len(flagged.filtered('reviewed'))
            inbox.still_look_count = len(flagged) - inbox.reviewed_count

    @api.depends('vendor_id', 'line_ids.include', 'line_ids.match_status')
    def _compute_approval_block(self):
        """v1.10.2: the same checks action_approve makes, in plain words, so the bottom bar can say what is missing."""
        for inbox in self:
            kind, msg = False, False
            ticked = inbox.line_ids.filtered('include')
            if not inbox.vendor_id:
                kind, msg = 'vendor', _('Pick the vendor this price list came from, then approve.')
            elif not ticked:
                kind, msg = 'none', _('No rows are ticked to import. Tick the rows you want, then approve.')
            elif ticked.filtered(lambda l: l.match_status == 'ambiguous'):
                n = len(ticked.filtered(lambda l: l.match_status == 'ambiguous'))
                kind, msg = 'ambiguous', _('%s ticked row(s) match several products. Pick the product on those rows '
                                          '(or untick them), then approve.', n)
            inbox.approval_block_kind, inbox.approval_block = kind, msg

    # ------------------------------------------------------------------ ORM
    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._auto_queue()
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'default_manufacturer_id' in vals and not self.env.context.get('av_no_auto_queue'):
            self.filtered(lambda r: r.state == 'preview').line_ids._match()
        if ('attachment_ids' in vals or 'pasted_text' in vals) and not self.env.context.get('av_no_auto_queue'):
            self._auto_queue()
        return res

    def _auto_queue(self):
        """Friction-free: a dropped file is queued immediately, no extra click."""
        for inbox in self.filtered(lambda r: r.state == 'draft' and (r.attachment_ids or _s(r.pasted_text))):
            inbox._queue()

    def _has_input(self):
        return bool(self.attachment_ids or _s(self.pasted_text))

    # ------------------------------------------------------------------ bridge
    @api.model
    def _bridge_dir(self):
        path = self.env['ir.config_parameter'].sudo().get_param(BRIDGE_PARAM)
        return path or os.path.join(config['data_dir'], 'av_pricelist_bridge')

    @api.model
    def _ensure_dir(self, path):
        if not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
        try:
            os.chmod(path, 0o777)  # the box-side processor (other NAS user) must write here
        except OSError:
            pass
        return path

    @staticmethod
    def _safe_name(name, index):
        base = re.sub(r'[^A-Za-z0-9._ -]+', '_', name or '').strip(' .') or 'file'
        return f'{index:02d}_{base[:120]}'

    def _job_payload(self, files):
        self.ensure_one()
        profile = self.profile_id or (self.vendor_id and self.env['av.vendor.import.profile'].search(
            [('vendor_id', '=', self.vendor_id.id)], limit=1))
        partners = self.env['res.partner'].search_read(
            [('supplier_rank', '>', 0)], ['name'], limit=500)
        return {
            'version': 1,
            'job_id': self.job_id,
            'db': self.env.cr.dbname,
            'inbox_id': self.id,
            'name': self.name,
            'created': fields.Datetime.to_string(fields.Datetime.now()),
            'vendor': self.vendor_id.name or '',
            'default_manufacturer': self.default_manufacturer_id.name or '',
            'column_map': profile.column_map() if profile else {},
            'header_row': profile.header_row if profile else 0,
            'known_vendors': [p['name'] for p in partners if p['name']],
            'known_manufacturers': self.env['av.manufacturer'].search([]).mapped('name'),
            'files': files,
        }

    def _queue(self):
        root = self._bridge_dir()
        queue_dir = self._ensure_dir(os.path.join(root, 'queue'))
        self._ensure_dir(os.path.join(root, 'results'))
        self._ensure_dir(os.path.join(root, 'archive'))
        for inbox in self:
            if not inbox._has_input():
                raise UserError(_('Drop a price list file (or paste the e-mail text) first.'))
            inbox.job_id = '%s-%s-%s' % (self.env.cr.dbname, inbox.id, secrets.token_hex(4))
            tmp = os.path.join(queue_dir, '.tmp-' + inbox.job_id)
            final = os.path.join(queue_dir, inbox.job_id)
            self._ensure_dir(tmp)
            files = []
            for index, att in enumerate(inbox.attachment_ids, start=1):
                fname = self._safe_name(att.name, index)
                with open(os.path.join(tmp, fname), 'wb') as fh:
                    fh.write(att.raw or b'')
                files.append({'name': att.name, 'file': fname, 'mimetype': att.mimetype})
            if _s(inbox.pasted_text):
                fname = self._safe_name('pasted_text.txt', len(files) + 1)
                with open(os.path.join(tmp, fname), 'w', encoding='utf-8') as fh:
                    fh.write(inbox.pasted_text)
                files.append({'name': 'Pasted text', 'file': fname, 'mimetype': 'text/plain', 'pasted': True})
            with open(os.path.join(tmp, 'job.json'), 'w', encoding='utf-8') as fh:
                json.dump(inbox._job_payload(files), fh, indent=1)
            for fname in os.listdir(tmp):
                try:
                    os.chmod(os.path.join(tmp, fname), 0o666)
                except OSError:
                    pass
            os.rename(tmp, final)
            name = inbox.name
            if not name or name == _('New price list'):
                if inbox.attachment_ids:
                    name = ', '.join(inbox.attachment_ids.mapped('name'))[:120]
                else:
                    first = next((l for l in inbox.pasted_text.splitlines() if l.strip()), '')
                    name = _('Pasted: %s', first.strip()[:60])
            inbox.with_context(av_no_auto_queue=True).write({
                'state': 'queued',
                'name': name,
                'queued_date': fields.Datetime.now(),
            })
            inbox._log(_('Queued for Grok Bot (%s file(s)).', len(files)))
        return True

    def _log(self, text):
        for inbox in self:
            stamp = fields.Datetime.to_string(fields.Datetime.now())
            inbox.with_context(av_no_auto_queue=True).log = ((inbox.log or '') + f'{stamp}  {text}\n')[-20000:]

    # ------------------------------------------------------------------ results
    @api.model
    def _cron_collect_results(self):
        self.search([('state', 'in', ('queued', 'preview', 'error')), ('job_id', '!=', False)])._collect_results()
        self._purge_archive()
        return True

    @api.model
    def _purge_archive(self, days=14):
        archive = os.path.join(self._bridge_dir(), 'archive')
        if not os.path.isdir(archive):
            return
        cutoff = time.time() - days * 86400
        for entry in os.listdir(archive):
            path = os.path.join(archive, entry)
            try:
                if os.path.getmtime(path) < cutoff:
                    shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
            except OSError:
                _logger.warning('Could not purge %s', path)

    def _collect_results(self):
        results_dir = os.path.join(self._bridge_dir(), 'results')
        archive = os.path.join(self._bridge_dir(), 'archive')
        status_dir = os.path.join(self._bridge_dir(), 'status')
        for inbox in self.filtered(lambda r: r.state in ('queued', 'preview', 'error') and r.job_id):
            path = os.path.join(results_dir, inbox.job_id + '.json')
            if not os.path.isfile(path):
                if inbox.state == 'queued':
                    inbox._read_bot_status(os.path.join(status_dir, inbox.job_id + '.json'))
                continue
            try:
                with open(path, encoding='utf-8') as fh:
                    result = json.load(fh)
                if inbox.state != 'queued' and not result.get('replace'):
                    continue  # a preview on screen is only replaced by a checked re-delivery
                if inbox.state != 'queued':
                    inbox._log(_('Grok Bot re-delivered a corrected reading; replacing the preview.'))
                inbox._apply_result(result)
                inbox.with_context(av_no_auto_queue=True).bot_status = False
            except Exception as exc:  # keep other inboxes going
                _logger.exception('Bad price-list result %s', path)
                inbox.with_context(av_no_auto_queue=True).write({'state': 'error'})
                inbox._log(_('Could not read the result file: %s', exc))
            try:
                self._ensure_dir(archive)
                os.replace(path, os.path.join(archive, os.path.basename(path)))
            except OSError:
                _logger.warning('Could not archive %s', path)
        return True

    def _read_bot_status(self, path):
        self.ensure_one()
        message = False
        if os.path.isfile(path):
            try:
                with open(path, encoding='utf-8') as fh:
                    message = json.load(fh).get('message') or _('Grok Bot is taking a closer look at this file.')
            except (OSError, ValueError):
                message = False
        if (self.bot_status or False) != message:
            self.with_context(av_no_auto_queue=True).bot_status = message
            if message:
                self._log(message)

    def _resolve_partner(self, name):
        if not _s(name):
            return self.env['res.partner']
        Partner = self.env['res.partner']
        return (Partner.search([('name', '=ilike', name), ('supplier_rank', '>', 0)], limit=1)
                or Partner.search([('name', '=ilike', name)], limit=1))

    def _apply_result(self, result):
        self.ensure_one()
        vals = {
            'processed_date': fields.Datetime.now(),
            'parser': _s(result.get('parser'))[:200],
            'confidence': _pct(result.get('confidence')),
            'notes': '\n'.join(result.get('notes') or []) or False,
            'column_map_text': '\n'.join(
                f'{src}  ->  {tgt}' for src, tgt in (result.get('column_map') or {}).items()) or False,
            'vendor_guess': _s(result.get('vendor_guess')) or False,
            'manufacturer_guess': _s(result.get('manufacturer_guess')) or False,
        }
        if result.get('status') == 'error' or not result.get('rows'):
            vals['state'] = 'error'
            self.with_context(av_no_auto_queue=True).write(vals)
            self._log(_('Grok Bot could not find price rows: %s', result.get('error') or _('no rows')))
            return
        if not self.vendor_id and vals['vendor_guess']:
            partner = self._resolve_partner(vals['vendor_guess'])
            if partner:
                vals['vendor_id'] = partner.id
        if not self.default_manufacturer_id and vals['manufacturer_guess']:
            mfr = self.env['av.manufacturer'].search([('name', '=ilike', vals['manufacturer_guess'])], limit=1)
            if mfr:
                vals['default_manufacturer_id'] = mfr.id
        vals['state'] = 'parsed'
        self.with_context(av_no_auto_queue=True).write(vals)
        self.line_ids.unlink()
        Line = self.env['av.pricelist.inbox.line']
        status_keys = dict(STOCK_STATUS_VALUES)
        line_vals = []
        for seq, row in enumerate(result.get('rows') or [], start=1):
            data = row.get('fields') or row
            lv = {
                'inbox_id': self.id,
                'sequence': seq,
                'source_line': int(row.get('line') or seq),
                'source_file': _s(row.get('file'))[:200] or False,
                'confidence': _pct(row.get('confidence', result.get('confidence'))),
                'parse_note': _s(row.get('note'))[:500] or False,
                'needs_review': bool(row.get('needs_review')),
                'map_no_advertise': bool(row.get('map_no_advertise')),
                'section': _s((row.get('fields') or {}).get('section') or row.get('section'))[:200] or False,
            }
            for target in LINE_TARGETS:
                if target not in data:
                    continue
                value = data.get(target)
                if target in FLOAT_TARGETS:
                    lv[target] = _to_float(value)
                elif target in INT_TARGETS:
                    lv[target] = int(round(_to_float(value)))
                elif target == 'stock_status':
                    text = _s(value)
                    lv[target] = text if text in status_keys else text[:100]
                else:
                    lv[target] = _s(value)[:2000] if target in ('description', 'notes') else _s(value)[:500]
            line_vals.append(lv)
        lines = Line.with_context(av_skip_match=True).create(line_vals)
        lines._match()
        lines._default_include()
        self.with_context(av_no_auto_queue=True).write({'state': 'preview'})
        self._log(_('Grok Bot read %(n)s row(s) with %(p)s (confidence %(c)s%%).',
                    n=len(lines), p=vals['parser'] or '-', c=int(vals['confidence'])))

    # ------------------------------------------------------------------ buttons
    def action_queue(self):
        for inbox in self:
            if inbox.state == 'done':
                raise UserError(_('This price list was already imported.'))
            inbox.line_ids.unlink()
            inbox.with_context(av_no_auto_queue=True).write({'state': 'draft', 'result_text': False, 'bot_status': False})
            inbox._queue()
        return True

    def action_refresh(self):
        self._collect_results()
        return True

    def action_rematch(self):
        self.line_ids._match()
        return True

    def action_include_all_new(self):
        self.line_ids.filtered(lambda l: l.match_status == 'new').with_context(av_auto_include=True).write({'include': True})
        return True

    def action_exclude_all_new(self):
        self.line_ids.filtered(lambda l: l.match_status == 'new').with_context(av_auto_include=True).write({'include': False})
        return True

    def action_create_vendor(self):
        self.ensure_one()
        if not self.vendor_guess:
            raise UserError(_('No vendor name was guessed; pick the vendor instead.'))
        partner = self._resolve_partner(self.vendor_guess) or self.env['res.partner'].create(
            {'name': self.vendor_guess, 'is_company': True, 'supplier_rank': 1})
        self.with_context(av_no_auto_queue=True).vendor_id = partner
        self.line_ids._match()
        return True

    def _rows_for_upsert(self, lines):
        rows = []
        for line in lines:
            data = {'__line__': line.source_line or line.sequence}
            for target in LINE_TARGETS:
                value = line[target]
                if target in FLOAT_TARGETS or target in INT_TARGETS:
                    if value:  # 0 / blank never overwrites a price
                        data[target] = value
                elif target == 'manufacturer':
                    if line.manufacturer_id:
                        data[target] = line.manufacturer_id.name
                    elif value:
                        data[target] = value
                elif target == 'qty_on_hand':
                    if _s(value) != '':
                        data[target] = value
                elif value:
                    data[target] = value
            if line.product_id:
                data['__product_id__'] = line.product_id.id
            rows.append(data)
        return rows

    def _run_upsert(self, dry_run):
        self.ensure_one()
        if not self.vendor_id:
            raise UserError(_('Pick the vendor this price list came from (or click "Create Vendor").'))
        lines = self.line_ids.filtered('include')
        if not lines:
            raise UserError(_('No rows are ticked to import.'))
        return self.env['av.vendor.price.intake'].upsert_rows(
            self.vendor_id, self._rows_for_upsert(lines),
            source_type='price_list',
            source_ref=(self.name or '')[:200],
            profile=self.profile_id,
            dry_run=dry_run,
            default_manufacturer=self.default_manufacturer_id,
            create_missing_manufacturers=True,
            create_missing_products=True,
        )

    def _summary(self, stats, title):
        lines = [
            title, '',
            _('Rows: %s', stats['rows']),
            _('New vendor price lines: %s', stats['created']),
            _('Changed lines: %s', stats['updated']),
            _('Unchanged: %s', stats['unchanged']),
            _('Skipped: %s', stats['skipped']),
            _('Errors: %s', stats['errors']),
            _('New products: %s', stats['products_created']),
            _('New manufacturers: %s', stats['manufacturers_created']),
            '', _('Details:'),
        ] + stats['notes']
        return '\n'.join(lines)

    def action_dry_run(self):
        self.ensure_one()
        with self.env.cr.savepoint() as sp:
            stats = self._run_upsert(dry_run=True)
            sp.rollback()
        self.with_context(av_no_auto_queue=True).result_text = self._summary(
            stats, _('CHECK ONLY - nothing was saved.'))
        return True

    def action_approve(self):
        for inbox in self:
            if inbox.state != 'preview':
                raise UserError(_('Only a price list that is ready to review can be approved.'))
            if inbox.line_ids.filtered(lambda l: l.include and l.match_status == 'ambiguous'):
                raise UserError(_('Some ticked rows match several products. Pick the product on those rows '
                                  '(or untick them), then approve.'))
            stats = inbox._run_upsert(dry_run=False)
            inbox.with_context(av_no_auto_queue=True).write({
                'state': 'done',
                'done_date': fields.Datetime.now(),
                'result_text': inbox._summary(stats, _('IMPORTED - changes saved.')),
            })
            inbox._log(_('Approved: %(c)s new / %(u)s changed / %(s)s skipped / %(e)s errors.',
                         c=stats['created'], u=stats['updated'], s=stats['skipped'], e=stats['errors']))
            if inbox.profile_id:
                inbox.profile_id.write({
                    'last_run_date': fields.Datetime.now(),
                    'run_count': inbox.profile_id.run_count + 1,
                })
        return True

    def action_review_next(self):
        """v1.10.2: open the Why? window on the first flagged row nobody answered yet."""
        self.ensure_one()
        line = self.line_ids._flag_queue().filtered(lambda l: not l.reviewed)[:1]
        return line.action_open_flag() if line else True

    def action_discard(self):
        for inbox in self:
            if inbox.state == 'done':
                raise UserError(_('Already imported; nothing to discard.'))
            inbox.line_ids.unlink()
            inbox.with_context(av_no_auto_queue=True).write({
                'state': 'draft', 'attachment_ids': [(5, 0, 0)], 'pasted_text': False,
                'result_text': False, 'notes': False, 'column_map_text': False,
                'confidence': 0.0, 'parser': False, 'job_id': False,
            })
            inbox._log(_('Discarded. Drop a new file to start again.'))
        return True

    def action_open_new(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'view_mode': 'form',
            'target': 'current',
        }


class AvPricelistInboxLine(models.Model):
    _name = 'av.pricelist.inbox.line'
    _description = 'AV Price List Preview Line'
    _order = 'inbox_id, review_rank, sequence, id'

    inbox_id = fields.Many2one('av.pricelist.inbox', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    include = fields.Boolean(string='Import', default=True)
    source_line = fields.Integer(string='Line')
    source_file = fields.Char(string='File')
    confidence = fields.Float(string='Conf. %', digits=(16, 0))
    parse_note = fields.Char(string='Read Note')
    needs_review = fields.Boolean(string='Review', help='Grok Bot was not sure about this row; it starts unticked.')
    review_rank = fields.Integer(compute='_compute_review_rank', store=True, index=True,
                                 help='0 = needs a look (shown first), 1 = everything else.')
    why = fields.Char(string='Why flagged / note', compute='_compute_why',
                      help='Why Grok Bot flagged this row (or what to know about it).')
    map_no_advertise = fields.Boolean(string='MAP: no advertising',
                                      help='The price list says this price may not be advertised (MAP left blank).')
    section = fields.Char(string='Section / Category')

    manufacturer = fields.Char(string='Brand')
    mpn = fields.Char(string='Part # / Model')
    vendor_sku = fields.Char(string='Vendor SKU')
    product_name = fields.Char(string='Name')
    description = fields.Text(string='Description')
    dealer_cost = fields.Float(string='Cost', digits='Product Price')
    prompt_pay_cost = fields.Float(string='Prompt Pay', digits='Product Price')
    map_price = fields.Float(string='MAP', digits='Product Price')
    msrp = fields.Float(string='MSRP', digits='Product Price')
    qty_on_hand = fields.Char(string='Qty')
    stock_status = fields.Char(string='Stock')
    availability = fields.Char()
    lead_time_days = fields.Integer(string='Lead Days')
    moq = fields.Integer(string='MOQ')
    vendor_url = fields.Char(string='URL')
    notes = fields.Char()

    match_status = fields.Selection(
        [('matched', 'Matched'), ('new', 'New Product'),
         ('ambiguous', 'Ambiguous'), ('invalid', 'Missing Info')],
        string='Match', readonly=True)
    match_note = fields.Char(string='Match Note', readonly=True)
    product_id = fields.Many2one('product.template', string='Catalog Product')
    manufacturer_id = fields.Many2one('av.manufacturer', string='Catalog Brand')
    current_cost = fields.Float(string='Current Cost', compute='_compute_current', digits='Product Price')
    cost_change = fields.Float(string='Change %', compute='_compute_current', digits=(16, 1))

    @api.depends('product_id', 'vendor_sku', 'mpn', 'dealer_cost', 'inbox_id.vendor_id')
    def _compute_current(self):
        Pricing = self.env['av.vendor.pricing']
        existing = {}
        vendors = self.mapped('inbox_id.vendor_id')
        products = self.mapped('product_id')
        if vendors and products:
            for pl in Pricing.search([('vendor_id', 'in', vendors.ids),
                                      ('product_template_id', 'in', products.ids)]):
                existing.setdefault((pl.vendor_id.id, pl.product_template_id.id), []).append(pl)
        for line in self:
            line.current_cost = 0.0
            line.cost_change = 0.0
            vendor = line.inbox_id.vendor_id
            if not (vendor and line.product_id):
                continue
            found = existing.get((vendor.id, line.product_id.id), [])
            sku = (line.vendor_sku or line.mpn or '').strip().upper()
            match = next((p for p in found if (p.vendor_sku or '').strip().upper() == sku), None) \
                or (found[0] if found else None)
            if match:
                line.current_cost = match.dealer_cost
                if match.dealer_cost and line.dealer_cost:
                    line.cost_change = (line.dealer_cost - match.dealer_cost) / match.dealer_cost * 100.0

    def write(self, vals):
        if vals.get('manufacturer_id') and 'manufacturer' not in vals and not self.env.context.get('av_skip_match'):
            vals['manufacturer'] = self.env['av.manufacturer'].browse(vals['manufacturer_id']).name
        if (('include' in vals or vals.get('product_id')) and 'reviewed' not in vals
                and not self.env.context.get('av_skip_match') and not self.env.context.get('av_auto_include')):
            vals = dict(vals, reviewed=True)  # v1.10.2: a hand tick / untick / product pick answers the flag
        res = super().write(vals)
        if not self.env.context.get('av_skip_match') and set(vals) & {'mpn', 'manufacturer', 'manufacturer_id', 'vendor_sku'}:
            self._match()
        if 'product_id' in vals and not self.env.context.get('av_skip_match'):
            for line in self.filtered('product_id'):
                line.with_context(av_skip_match=True).write({
                    'match_status': 'matched', 'match_note': _('Picked by hand'), 'include': True,
                    'manufacturer_id': line.product_id.av_manufacturer_id.id or line.manufacturer_id.id})
        return res

    @api.depends('needs_review', 'match_status')
    def _compute_review_rank(self):
        for line in self:
            line.review_rank = 0 if (line.needs_review or line.match_status in ('ambiguous', 'invalid')) else 1

    flagged = fields.Boolean(compute='_compute_flagged', help='Row needs a human look (orange flag).')
    reviewed = fields.Boolean(string='Reviewed', copy=False,
                              help='You answered this flagged row (Import / Skip, or ticked / unticked it by hand).')
    flag_position = fields.Char(compute='_compute_flag_nav', string='Flagged row')
    flag_left = fields.Integer(compute='_compute_flag_nav', string='Flagged rows left')
    inbox_block = fields.Char(related='inbox_id.approval_block', string='Approval blocked')
    inbox_included_count = fields.Integer(related='inbox_id.included_count', string='Will import')
    inbox_state = fields.Selection(related='inbox_id.state', string='Import state')

    def _flag_queue(self):
        """Flagged rows of the same import(s), in the order the Preview shows them."""
        return self.filtered('flagged').sorted(lambda l: (l.review_rank, l.sequence, l.id))

    @api.depends('flagged', 'reviewed', 'inbox_id.line_ids.reviewed', 'inbox_id.line_ids.flagged')
    def _compute_flag_nav(self):
        for line in self:
            queue = line.inbox_id.line_ids._flag_queue()
            ids = queue.ids
            line.flag_position = (_('%(i)s of %(n)s', i=ids.index(line.id) + 1, n=len(ids))
                                  if line.id in ids else False)
            line.flag_left = len(queue.filtered(lambda l: not l.reviewed))

    def _flag_next(self):
        """The next flagged row nobody answered yet (after this one, wrapping around)."""
        self.ensure_one()
        queue = self.inbox_id.line_ids._flag_queue()
        ids = queue.ids
        start = ids.index(self.id) + 1 if self.id in ids else 0
        ordered = queue[start:] + queue[:start]
        return ordered.filtered(lambda l: not l.reviewed and l.id != self.id)[:1]

    def _flag_after_answer(self):
        nxt = self._flag_next()
        if nxt:
            return nxt.action_open_flag()
        return self.action_open_flag()  # same window, now showing "All reviewed - Approve & Import"

    def action_flag_back(self):
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_flag_next(self):
        self.ensure_one()
        nxt = self._flag_next()
        return nxt.action_open_flag() if nxt else self.action_flag_back()

    def action_flag_approve(self):
        self.ensure_one()
        self.inbox_id.action_approve()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}
    flag_reason = fields.Text(compute='_compute_flag_reason', string='Why it was flagged')

    @api.depends('needs_review', 'match_status')
    def _compute_flagged(self):
        for line in self:
            line.flagged = bool(line.needs_review or line.match_status in ('ambiguous', 'invalid'))

    @api.depends('needs_review', 'match_status', 'parse_note', 'match_note', 'cost_change')
    def _compute_flag_reason(self):
        """Plain-language reason for the flag pop-up (import-job data only)."""
        for line in self:
            msgs = []
            if line.match_status == 'invalid':
                msgs.append(_('This row is missing information (%s). Fix it in the list before importing.',
                              line.match_note or _('no part number')))
            elif line.match_status == 'ambiguous':
                msgs.append(_('More than one product in the catalog matches this part number. '
                              'Pick the right product in the list before importing.'))
            if line.needs_review:
                notes = line._plain_parse_notes()
                if notes:
                    msgs.append(_('Grok Bot was not sure it read this row correctly:'))
                    msgs.extend('• %s' % n for n in notes)
                else:
                    msgs.append(_('Grok Bot was not sure it read this row correctly.'))
                msgs.append(_('Compare the prices below with the price list, then Skip or Import.'))
                if line.match_status == 'new':
                    brand = re.search(r'[Nn]ew brand "([^"]+)"', line.match_note or '')
                    msgs.append(_('Import adds it to the catalog as a new product (new brand "%s").', brand.group(1))
                                if brand else _('Import adds it to the catalog as a new product.'))
            if line.cost_change and abs(line.cost_change) >= 20:
                msgs.append(_('The cost changed %+.0f%% compared with the current cost.', line.cost_change))
            line.flag_reason = '\n'.join(msgs) or False

    _PLAIN_FIELD_LABELS = {
        'dealer_cost': 'Cost', 'prompt_pay_cost': 'Prompt-pay cost', 'map_price': 'MAP', 'msrp': 'MSRP',
        'qty_on_hand': 'Qty', 'stock_status': 'Stock', 'lead_time_days': 'Lead time', 'moq': 'Minimum order',
        'vendor_sku': 'Vendor SKU', 'mpn': 'Part #', 'manufacturer': 'Brand', 'description': 'Description',
        'availability': 'Availability', 'section': 'Section',
    }

    def _plain_parse_notes(self):
        """v1.10.1: turn the reader's technical notes into plain sentences for the "Why?" window."""
        self.ensure_one()
        out = []
        for part in [p.strip() for p in re.split(r'[;\n]+', self.parse_note or '') if p.strip()]:
            m = re.match(r'^(\w+)\s+"(.*)"\s+is not a number$', part)
            if m and m.group(1) in self._PLAIN_FIELD_LABELS:
                label, val = self._PLAIN_FIELD_LABELS[m.group(1)], m.group(2)
                extra = ''
                if m.group(1) == 'map_price' and 'advertis' in val.lower():
                    extra = _(' (the brand does not allow an advertised price)')
                out.append(_('The %(label)s column says "%(val)s" instead of a number%(extra)s, so it was left blank.',
                             label=label, val=val, extra=extra))
                continue
            for key, label in self._PLAIN_FIELD_LABELS.items():
                part = re.sub(r'\b%s\b' % key, label, part)
            out.append(part[:1].upper() + part[1:])
        return out

    def action_open_flag(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Flagged row %s', self.flag_position) if self.flag_position else _('Flagged row'),
            'res_model': 'av.pricelist.inbox.line',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('av_products.view_av_pricelist_inbox_line_flag').id, 'form')],
            'target': 'new',
        }

    def action_flag_skip(self):
        self.with_context(av_skip_match=True).write({'include': False, 'reviewed': True})
        return self._flag_after_answer()

    def action_flag_import(self):
        from odoo.exceptions import UserError
        for line in self:
            if line.match_status in ('ambiguous', 'invalid'):
                raise UserError(_('This row cannot be imported yet: %s', line.flag_reason or line.match_note or ''))
        self.with_context(av_skip_match=True).write({'include': True, 'reviewed': True})
        return self._flag_after_answer()

    @api.depends('needs_review', 'match_status', 'parse_note', 'match_note')
    def _compute_why(self):
        for line in self:
            parts = []
            if line.parse_note:
                parts.append(line.parse_note)
            if line.match_status in ('ambiguous', 'invalid') and line.match_note:
                parts.append(line.match_note)
            if line.needs_review and not parts:
                parts.append(_('Grok Bot was not sure about this row'))
            line.why = '; '.join(parts) or False

    def _match(self):
        Product = self.env['product.template'].with_context(active_test=False)
        Manufacturer = self.env['av.manufacturer']
        Pricing = self.env['av.vendor.pricing'].with_context(active_test=False)
        mfr_cache = {}
        for line in self:
            inbox = line.inbox_id
            vals = {'product_id': False, 'match_status': 'new', 'match_note': False}
            mfr = Manufacturer
            name = _s(line.manufacturer)
            if name:
                low = name.lower()
                if low not in mfr_cache:
                    mfr_cache[low] = Manufacturer.search([('name', '=ilike', name)], limit=1)
                mfr = mfr_cache[low]
            if not mfr and not name:
                mfr = inbox.default_manufacturer_id
            vals['manufacturer_id'] = mfr.id or False
            key = mpn_key(line.mpn)
            sku = _s(line.vendor_sku) or _s(line.mpn)
            if not key and not sku:
                vals.update(match_status='invalid', match_note=_('No part number on this row'))
                line.with_context(av_skip_match=True).write(vals)
                continue
            candidates = Product.search([('av_mpn_key', '=', key)]) if key else Product
            if mfr and candidates:
                candidates = candidates.filtered(lambda p: p.av_manufacturer_id == mfr)
            elif name and candidates:
                # brand in file is not in the catalog yet
                candidates = Product
            if not candidates and inbox.vendor_id and sku:
                known = Pricing.search([('vendor_id', '=', inbox.vendor_id.id),
                                        ('vendor_sku', '=ilike', sku)], limit=2)
                candidates = known.mapped('product_template_id')
            if len(candidates) == 1:
                vals.update(product_id=candidates.id, match_status='matched',
                            match_note=_('Matched %s', candidates.display_name))
                if not vals['manufacturer_id']:
                    vals['manufacturer_id'] = candidates.av_manufacturer_id.id or False
            elif len(candidates) > 1:
                vals.update(match_status='ambiguous',
                            match_note=_('Matches %s products - pick one', len(candidates)))
            elif not key:
                vals.update(match_status='invalid', match_note=_('Only a vendor SKU; add the part number to create it'))
            elif not mfr and not name:
                vals.update(match_status='invalid', match_note=_('New part - add the brand to create it'))
            else:
                vals['match_note'] = _('Not in catalog yet') if mfr else _('New brand "%s" and new product', name)
            line.with_context(av_skip_match=True).write(vals)
        return True

    def _default_include(self):
        for line in self:
            include = not line.needs_review and (line.match_status == 'matched' or (
                line.match_status == 'new' and line.inbox_id.create_new_products))
            line.with_context(av_skip_match=True).include = include

    def action_open_product(self):
        self.ensure_one()
        if not self.product_id:
            return False
        return {
            'type': 'ir.actions.act_window', 'res_model': 'product.template',
            'res_id': self.product_id.id, 'view_mode': 'form', 'target': 'current',
        }
