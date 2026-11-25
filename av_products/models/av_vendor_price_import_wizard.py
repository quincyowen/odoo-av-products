import base64

from odoo import fields, models, _
from odoo.exceptions import UserError

from ..tools.price_list_parser import map_row


class AvVendorPriceImportWizard(models.TransientModel):
    _name = 'av.vendor.price.import.wizard'
    _description = 'AV Vendor Price List Import'

    profile_id = fields.Many2one('av.vendor.import.profile', string='Import Profile', required=True)
    vendor_id = fields.Many2one(related='profile_id.vendor_id', string='Vendor')
    import_file = fields.Binary(string='Price List File', required=True)
    import_filename = fields.Char(string='Filename')
    dry_run = fields.Boolean(
        string='Dry Run Only', default=True,
        help='Preview every change (old -> new prices) without saving anything.',
    )
    state = fields.Selection([('draft', 'Draft'), ('done', 'Done')], default='draft')
    result_text = fields.Text(string='Results', readonly=True)
    rows_read = fields.Integer(readonly=True)
    created_count = fields.Integer(string='New Vendor Lines', readonly=True)
    updated_count = fields.Integer(string='Price/Stock Changes', readonly=True)
    unchanged_count = fields.Integer(string='Unchanged', readonly=True)
    skipped_count = fields.Integer(string='Skipped', readonly=True)
    error_count = fields.Integer(string='Errors', readonly=True)
    products_created_count = fields.Integer(string='New Products', readonly=True)

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'view_mode': 'form',
            'res_id': self.id,
            'target': 'new',
        }

    def action_run(self):
        self.ensure_one()
        profile = self.profile_id
        if not self.import_file:
            raise UserError(_('Please upload the vendor price list file.'))
        column_map = profile.column_map()
        targets = set(column_map.values())
        if not targets & {'mpn', 'vendor_sku'}:
            raise UserError(_('Profile "%s" must map at least an MPN/Model or Vendor SKU column.', profile.name))

        headers, rows = profile.read_file(base64.b64decode(self.import_file), self.import_filename)
        missing_cols = [col for col, target in column_map.items() if target != 'ignore' and col not in headers]
        mapped_rows = []
        for row in rows:
            data = map_row(row, column_map)
            data['__line__'] = row.get('__line__')
            mapped_rows.append(data)

        stats = self.env['av.vendor.price.intake'].upsert_rows(
            profile.vendor_id, mapped_rows,
            source_type='price_list',
            source_ref=self.import_filename or profile.name,
            profile=profile,
            dry_run=self.dry_run,
            default_manufacturer=profile.default_manufacturer_id,
            create_missing_manufacturers=profile.create_missing_manufacturers,
            create_missing_products=profile.create_missing_products,
            msrp_discount_pct=profile.msrp_discount_pct,
            missing_item_action=profile.missing_item_action,
        )

        mode = _('DRY RUN - nothing was saved.') if self.dry_run else _('IMPORT COMPLETE - changes saved.')
        lines = [
            mode,
            _('Profile: %(p)s   Vendor: %(v)s   File: %(f)s',
              p=profile.name, v=profile.vendor_id.name, f=self.import_filename or '-'),
            '',
            _('Rows read: %s', stats['rows']),
            _('New vendor lines: %s', stats['created']),
            _('Changed lines: %s', stats['updated']),
            _('Unchanged: %s', stats['unchanged']),
            _('Skipped: %s', stats['skipped']),
            _('Errors: %s', stats['errors']),
            _('New products: %s', stats['products_created']),
        ]
        if stats.get('missing_flagged'):
            lines.append(_('Missing from file: %s', stats['missing_flagged']))
        if missing_cols:
            lines += ['', _('WARNING: mapped columns not found in this file: %s', ', '.join(missing_cols))]
        lines += ['', _('Details:')] + stats['notes']
        summary = '\n'.join(lines)

        self.write({
            'state': 'done',
            'result_text': summary,
            'rows_read': stats['rows'],
            'created_count': stats['created'],
            'updated_count': stats['updated'],
            'unchanged_count': stats['unchanged'],
            'skipped_count': stats['skipped'],
            'error_count': stats['errors'],
            'products_created_count': stats['products_created'],
        })
        if not self.dry_run:
            profile.write({
                'last_run_date': fields.Datetime.now(),
                'last_run_summary': '\n'.join(lines[:12]),
                'run_count': profile.run_count + 1,
            })
        return self._reopen()

    def action_reset(self):
        self.ensure_one()
        self.write({'state': 'draft', 'result_text': False})
        return self._reopen()

    def action_open_comparison(self):
        action = self.env.ref('av_products.action_av_vendor_comparison').read()[0]
        action['domain'] = [('vendor_id', '=', self.profile_id.vendor_id.id)]
        return action
