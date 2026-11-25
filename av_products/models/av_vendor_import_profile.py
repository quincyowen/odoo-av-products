import base64

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..tools.price_list_parser import TARGET_FIELDS, clean, guess_target, read_table


class AvVendorImportProfile(models.Model):
    _name = 'av.vendor.import.profile'
    _description = 'AV Vendor Price List Import Profile'
    _order = 'vendor_id, name'

    name = fields.Char(string='Profile Name', required=True,
                       help='e.g. "ADI monthly price file" or "Shure dealer price list".')
    active = fields.Boolean(default=True)
    vendor_id = fields.Many2one(
        'res.partner', string='Vendor', required=True, index=True,
        help='Who you buy from with this price list (distributor or direct manufacturer).',
    )
    vendor_type = fields.Selection(
        [('distributor', 'Distributor'), ('direct', 'Direct from Manufacturer'),
         ('retailer', 'Retailer / Web Store'), ('other', 'Other')],
        string='Vendor Type', default='distributor',
    )
    intake_method = fields.Selection(
        [('price_list', 'Price List File (CSV / Excel)'),
         ('dealer_site', 'Dealer Website (planned)'),
         ('api', 'API / Sync Feed (planned)')],
        string='Intake Method', default='price_list', required=True,
    )

    # File layout
    file_type = fields.Selection(
        [('auto', 'Auto-detect'), ('csv', 'CSV / Text'), ('xlsx', 'Excel (.xlsx)'), ('xls', 'Excel 97-2003 (.xls)')],
        default='auto', required=True,
    )
    header_row = fields.Integer(string='Header Row', default=1,
                                help='Row number that contains the column headings (1 = first row).')
    sheet_name = fields.Char(string='Sheet Name', help='Excel only. Leave blank for the first sheet.')
    delimiter = fields.Char(string='CSV Delimiter', size=3,
                            help='Leave blank to auto-detect. Use \\t for tab.')
    encoding = fields.Char(string='Encoding', default='utf-8-sig')

    # Matching / defaults
    default_manufacturer_id = fields.Many2one(
        'av.manufacturer', string='Default Manufacturer',
        help='Used when the file has no manufacturer column (typical for direct '
             'manufacturer price lists such as Shure or Symetrix).',
    )
    create_missing_manufacturers = fields.Boolean(string='Create Missing Manufacturers')
    create_missing_products = fields.Boolean(
        string='Create Missing Products',
        help='Add products that are not in the catalog yet (matched on manufacturer + MPN). '
             'Off by default so a large distributor file only prices what you already carry.',
    )
    msrp_discount_pct = fields.Float(
        string='Dealer Discount off MSRP %',
        help='If a row has MSRP but no dealer cost, dealer cost = MSRP x (1 - discount).',
    )
    missing_item_action = fields.Selection(
        [('none', 'Leave as is'), ('out_of_stock', 'Mark Out of Stock'), ('archive', 'Archive Vendor Line')],
        string='Items Missing From New File', default='none', required=True,
        help='What to do with lines this profile imported before that are absent from the new file.',
    )

    line_ids = fields.One2many('av.vendor.import.profile.line', 'profile_id', string='Column Mapping', copy=True)
    sample_file = fields.Binary(string='Sample File', attachment=True)
    sample_filename = fields.Char(string='Sample Filename')

    last_run_date = fields.Datetime(string='Last Run', readonly=True)
    last_run_summary = fields.Text(string='Last Run Summary', readonly=True)
    run_count = fields.Integer(string='Runs', readonly=True)
    pricing_count = fields.Integer(compute='_compute_pricing_count', string='Vendor Lines')
    notes = fields.Text()

    _sql_constraints = [
        ('header_row_positive', 'CHECK(header_row >= 1)', 'Header row must be 1 or more.'),
    ]

    def _compute_pricing_count(self):
        data = self.env['av.vendor.pricing']._read_group(
            [('import_profile_id', 'in', self.ids)], ['import_profile_id'], ['__count'])
        counts = {profile.id: count for profile, count in data}
        for profile in self:
            profile.pricing_count = counts.get(profile.id, 0)

    @api.onchange('vendor_id')
    def _onchange_vendor_id(self):
        if self.vendor_id and not self.name:
            self.name = _('%s price list', self.vendor_id.name)

    def read_file(self, content, filename=''):
        self.ensure_one()
        try:
            return read_table(
                content, filename=filename, file_type=self.file_type,
                header_row=self.header_row or 1, sheet_name=self.sheet_name or None,
                delimiter=self.delimiter or None, encoding=self.encoding or 'utf-8-sig',
            )
        except Exception as exc:
            raise UserError(_('Could not read %(file)s: %(err)s', file=filename or _('the file'), err=exc))

    def column_map(self):
        self.ensure_one()
        return {line.source_column: line.target_field for line in self.line_ids if line.target_field}

    def action_detect_columns(self):
        """Read the sample file headers and propose a mapping (keeps existing lines)."""
        for profile in self:
            if not profile.sample_file:
                raise UserError(_('Upload a sample price list file first.'))
            headers, rows = profile.read_file(base64.b64decode(profile.sample_file), profile.sample_filename)
            if not headers:
                raise UserError(_('No header row found. Check the Header Row setting.'))
            existing = {line.source_column for line in profile.line_ids}
            used_targets = {line.target_field for line in profile.line_ids if line.target_field not in (False, 'ignore')}
            first = rows[0] if rows else {}
            commands = []
            for seq, header in enumerate(headers, start=1):
                if header in existing:
                    continue
                target = guess_target(header)
                if target in used_targets:
                    target = False
                if target:
                    used_targets.add(target)
                commands.append((0, 0, {
                    'sequence': seq * 10,
                    'source_column': header,
                    'target_field': target or 'ignore',
                    'sample_value': clean(first.get(header))[:100],
                }))
            if commands:
                profile.write({'line_ids': commands})
        return True

    def action_open_import_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Import Price List: %s', self.name),
            'res_model': 'av.vendor.price.import.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_profile_id': self.id},
        }

    def action_open_pricing(self):
        self.ensure_one()
        action = self.env.ref('av_products.action_av_vendor_comparison').read()[0]
        action['domain'] = [('import_profile_id', '=', self.id)]
        action['context'] = {}
        return action


class AvVendorImportProfileLine(models.Model):
    _name = 'av.vendor.import.profile.line'
    _description = 'AV Vendor Import Profile Column'
    _order = 'sequence, id'

    profile_id = fields.Many2one('av.vendor.import.profile', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    source_column = fields.Char(string='Column in Vendor File', required=True)
    target_field = fields.Selection(TARGET_FIELDS, string='Maps To', default='ignore', required=True)
    sample_value = fields.Char(string='Sample Value', readonly=True)
