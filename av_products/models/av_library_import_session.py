import base64
import csv
import io
import re

from markupsafe import Markup
from odoo import fields, models, _
from odoo.exceptions import UserError

from .av_library_import_session_field_map import engine_column_for, header_alias_for


TARGET_FIELD_SELECTION = [
    ('__ignore__', 'Do Not Import'),

    ('manufacturer', 'Manufacturer'),
    ('mpn', 'Manufacturer Part Number / MPN'),
    ('product_name', 'Product Name'),
    ('equipment_type', 'Equipment Type'),
    ('customer_descriptor', 'Customer Descriptor'),
    ('short_description', 'Short Description'),
    ('datasheet_url', 'Datasheet URL'),
    ('support_url', 'Support URL'),
    ('lifecycle_status', 'Lifecycle Status'),

    ('width_in', 'Width In'),
    ('height_in', 'Height In'),
    ('depth_in', 'Depth In'),
    ('weight_lb', 'Weight Lb'),
    ('power_draw_watts', 'Power Draw Watts'),
    ('rack_units', 'Rack Units'),
    ('networked', 'Networked'),
    ('network_port_count', 'Network Port Count'),
    ('poe_powered', 'PoE Powered'),
    ('poe_wattage', 'PoE Wattage'),
    ('dante_enabled', 'Dante Enabled'),
    ('ndi_enabled', 'NDI Enabled'),
    ('redundant_psu', 'Redundant PSU'),
    ('cooling_required', 'Cooling Required'),
    ('proposal_visible', 'Proposal Visible'),
    ('import_source', 'Product Import Source'),
    ('import_notes', 'Product Import Notes'),

    ('vendor', 'Vendor'),
    ('vendor_sku', 'Vendor SKU'),
    ('dealer_cost', 'Dealer Cost'),
    ('prompt_pay_cost', 'Prompt Pay Cost'),
    ('map_price', 'MAP Price'),
    ('msrp', 'MSRP'),
    ('registration_price', 'Registration Price'),
    ('availability', 'Availability'),
    ('lead_time_days', 'Lead Time Days'),
    ('moq', 'Minimum Order Qty'),
    ('vendor_notes', 'Vendor Notes'),
    ('vendor_import_source', 'Vendor Import Source'),
    ('vendor_import_notes', 'Vendor Import Notes'),

    ('document_name', 'Document Name'),
    ('document_type', 'Document Type'),
    ('document_visibility', 'Document Visibility'),
    ('document_url', 'Document URL'),
    ('attachment_filename', 'Attachment Filename'),
    ('document_notes', 'Document Notes'),

    ('connector_type', 'Connector Type'),
    ('connector_direction', 'Connector Direction'),
    ('connector_quantity', 'Connector Quantity'),
    ('connector_notes', 'Connector Notes'),
]

CANONICAL_FIELD_ORDER = [
    'manufacturer',
    'mpn',
    'product_name',
    'equipment_type',
    'customer_descriptor',
    'short_description',
    'datasheet_url',
    'support_url',
    'lifecycle_status',
    'width_in',
    'height_in',
    'depth_in',
    'weight_lb',
    'power_draw_watts',
    'rack_units',
    'networked',
    'network_port_count',
    'poe_powered',
    'poe_wattage',
    'dante_enabled',
    'ndi_enabled',
    'redundant_psu',
    'cooling_required',
    'proposal_visible',
    'import_source',
    'import_notes',
    'vendor',
    'vendor_sku',
    'dealer_cost',
    'prompt_pay_cost',
    'map_price',
    'msrp',
    'registration_price',
    'availability',
    'lead_time_days',
    'moq',
    'vendor_notes',
    'vendor_import_source',
    'vendor_import_notes',
    'document_name',
    'document_type',
    'document_visibility',
    'document_url',
    'attachment_filename',
    'document_notes',
    'connector_type',
    'connector_direction',
    'connector_quantity',
    'connector_notes',
]


class AvLibraryImportSession(models.Model):
    _name = 'av.library.import.session'
    _description = 'AV Library Import Session'
    _order = 'create_date desc, id desc'

    name = fields.Char(
        string='Import Name',
        default='New AV Library Import',
        required=True,
    )

    import_type = fields.Selection(
        [
            ('full_library', 'Full Library'),
            ('products', 'Products'),
            ('vendor_pricing', 'Vendor Pricing'),
            ('product_documents', 'Product Documents'),
            ('product_connectors', 'Product Connectors'),
        ],
        string='Import Type',
        required=True,
        default='full_library',
    )

    import_file = fields.Binary(string='CSV File', required=True)
    import_filename = fields.Char(string='Filename')

    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('mapped', 'Fields Matched'),
            ('tested', 'Tested'),
            ('imported', 'Imported'),
            ('failed', 'Failed'),
        ],
        string='Status',
        default='draft',
        required=True,
    )

    mapping_line_ids = fields.One2many(
        'av.library.import.session.field.map',
        'session_id',
        string='Field Matches',
    )

    tested_at = fields.Datetime(string='Tested At', readonly=True)
    imported_at = fields.Datetime(string='Imported At', readonly=True)

    created_count = fields.Integer(string='Created', readonly=True)
    updated_count = fields.Integer(string='Updated', readonly=True)
    skipped_count = fields.Integer(string='Skipped', readonly=True)

    result_text = fields.Text(string='Import Results', readonly=True)
    result_line_ids = fields.One2many('av.library.import.result.line', 'session_id', string='Structured Result Lines', readonly=True)
    issue_line_ids = fields.One2many('av.library.import.issue', 'session_id', string='Validation Issues')
    result_line_html = fields.Html(string='Detailed Line Results', compute='_compute_result_line_html', sanitize=False)
    full_dataset_html = fields.Html(string='Full Uploaded Data', compute='_compute_full_dataset_html', sanitize=False)

    def _parse_count(self, result_text, label):
        match = re.search(rf'^{label}:\s*(\d+)', result_text or '', re.MULTILINE)
        return int(match.group(1)) if match else 0

    def _read_csv_text(self):
        self.ensure_one()

        if not self.import_file:
            raise UserError(_('Please upload a CSV file first.'))

        filename = self.import_filename or ''
        if filename and not filename.lower().endswith('.csv'):
            raise UserError(_('This importer currently supports CSV files only. Please upload a .csv file.'))

        try:
            decoded = base64.b64decode(self.import_file)
            return decoded.decode('utf-8-sig')
        except Exception as exc:
            raise UserError(_('Could not read the uploaded CSV file: %s') % exc)

    def _normalize_header(self, value):
        return re.sub(r'[^a-z0-9]+', '', (value or '').strip().lower())

    def _auto_match_target(self, source_column):
        normalized = self._normalize_header(source_column)

        aliases = {
            'manufacturer': 'manufacturer',
            'manufacture': 'manufacturer',
            'mfg': 'manufacturer',
            'brand': 'manufacturer',
            'make': 'manufacturer',

            'mpn': 'mpn',
            'manufacturerpartnumber': 'mpn',
            'manufacturerpart': 'mpn',
            'partnumber': 'mpn',
            'part': 'mpn',
            'model': 'mpn',
            'modelnumber': 'mpn',
            'sku': 'vendor_sku',

            'productname': 'product_name',
            'name': 'product_name',
            'itemname': 'product_name',
            'description': 'product_name',
            'productdescription': 'short_description',
            'shortdescription': 'short_description',

            'equipmenttype': 'equipment_type',
            'category': 'equipment_type',
            'type': 'equipment_type',

            'datasheet': 'datasheet_url',
            'datasheeturl': 'datasheet_url',
            'specsheet': 'document_url',
            'specsheeturl': 'document_url',
            'documenturl': 'document_url',
            'url': 'document_url',
            'supporturl': 'support_url',

            'vendor': 'vendor',
            'supplier': 'vendor',
            'distributor': 'vendor',
            'vendorsku': 'vendor_sku',
            'suppliersku': 'vendor_sku',
            'distributorsku': 'vendor_sku',
            'itemnumber': 'vendor_sku',

            'dealercost': 'dealer_cost',
            'dealerprice': 'dealer_cost',
            'cost': 'dealer_cost',
            'netcost': 'dealer_cost',
            'price': 'dealer_cost',
            'promptpaycost': 'prompt_pay_cost',
            'promptpay': 'prompt_pay_cost',
            'map': 'map_price',
            'mapprice': 'map_price',
            'minimumadvertisedprice': 'map_price',
            'msrp': 'msrp',
            'listprice': 'msrp',
            'retailprice': 'msrp',
            'registrationprice': 'registration_price',

            'availability': 'availability',
            'stock': 'availability',
            'leadtime': 'lead_time_days',
            'leadtimedays': 'lead_time_days',
            'moq': 'moq',
            'minimumorderquantity': 'moq',

            'documentname': 'document_name',
            'documenttype': 'document_type',
            'documentvisibility': 'document_visibility',
            'attachmentfilename': 'attachment_filename',

            'connectortype': 'connector_type',
            'connector': 'connector_type',
            'connectiontype': 'connector_type',
            'connectordirection': 'connector_direction',
            'direction': 'connector_direction',
            'connectorquantity': 'connector_quantity',
            'quantity': 'connector_quantity',
            'connectornotes': 'connector_notes',
            'notes': 'connector_notes',
        }

        type_alias = header_alias_for(self.import_type, normalized)
        if type_alias:
            return type_alias

        if normalized in aliases:
            return aliases[normalized]

        # Fall back to an exact match on the canonical target name so the
        # module's own template headers (e.g. lifecycle_status, vendor_notes,
        # document_url) are matched instead of silently ignored.
        for canonical_field in CANONICAL_FIELD_ORDER:
            if self._normalize_header(canonical_field) == normalized:
                return canonical_field

        return '__ignore__'


    def _compute_result_line_html(self):
        def esc(value):
            import html
            return html.escape(value or '')

        for session in self:
            raw = session.result_text or ''
            rows = []

            for line in raw.splitlines():
                clean = line.strip()
                if not clean:
                    continue

                lower = clean.lower()
                is_detail_line = (
                    clean.startswith('TEST row')
                    or clean.startswith('IMPORT row')
                    or clean.startswith('DRY RUN row')
                    or clean.startswith('REVIEW row')
                )

                if not is_detail_line:
                    continue

                if any(word in lower for word in ['error', 'invalid', 'missing required', 'cannot import', 'failed', 'would skip', 'skipped']):
                    label = 'RED'
                    css = 'background:#f8d7da; border-left:6px solid #dc3545; color:#842029;'
                elif any(word in lower for word in ['review', 'suspect', 'blank', 'different', 'similar', 'warning']):
                    label = 'YELLOW'
                    css = 'background:#fff3cd; border-left:6px solid #ffc107; color:#664d03;'
                else:
                    label = 'GREEN'
                    css = 'background:#d1e7dd; border-left:6px solid #198754; color:#0f5132;'

                rows.append(
                    f'<div style="padding:10px 12px; margin:8px 0; border-radius:4px; {css}">'
                    f'<strong>{label}</strong> — {esc(clean)}'
                    f'</div>'
                )

            if rows:
                html_value = (
                    '<div style="font-size:15px; line-height:1.45;">'
                    '<p><strong>Line-by-line test results</strong></p>'
                    + ''.join(rows) +
                    '</div>'
                )
            else:
                html_value = (
                    '<div style="padding:10px 12px; background:#e2e3e5; border-left:6px solid #6c757d; border-radius:4px;">'
                    '<strong>No detailed row/action lines were found.</strong>'
                    '</div>'
                )

            session.result_line_html = Markup(html_value)


    def _compute_full_dataset_html(self):
        def esc(value):
            import html
            return html.escape(str(value or ''))

        for session in self:
            rows = []

            for line in session.mapping_line_ids.sorted(lambda l: l.sequence or 0):
                source = esc(line.source_column)
                sample = esc(line.sample_value)
                target = esc(dict(line._fields['target_field'].selection).get(line.target_field, line.target_field or ''))

                if not line.source_column:
                    label = 'RED'
                    css = 'background:#f8d7da; border-left:6px solid #dc3545; color:#842029;'
                    note = 'Blocking issue — this row has no CSV column name.'
                elif not line.active:
                    label = 'IGNORED'
                    css = 'background:#f8f9fa; border-left:6px solid #ced4da; color:#495057;'
                    note = 'Ignored — this column will not be imported.'
                elif not line.target_field:
                    label = 'YELLOW'
                    css = 'background:#fff3cd; border-left:6px solid #ffc107; color:#664d03;'
                    note = 'Review needed — choose the AV Library field this CSV column should match.'
                else:
                    label = 'GREEN'
                    css = 'background:#d1e7dd; border-left:6px solid #198754; color:#0f5132;'
                    note = 'Good — this column is active and matched.'

                rows.append(
                    f'<div style="padding:10px 12px; margin:8px 0; border-radius:4px; {css}">'
                    f'<strong>{label}</strong> — '
                    f'<strong>CSV Column:</strong> {source} '
                    f'&nbsp; | &nbsp; <strong>Sample:</strong> {sample} '
                    f'&nbsp; | &nbsp; <strong>Matched To:</strong> {target}'
                    f'<br/><span style="font-size:13px;">{note}</span>'
                    f'</div>'
                )

            if rows:
                session.full_dataset_html = Markup(
                    '<div style="font-size:15px; line-height:1.45;">'
                    '<p><strong>Full uploaded data review</strong></p>'
                    '<p>Every uploaded CSV column is shown below in import order.</p>'
                    + ''.join(rows) +
                    '</div>'
                )
            else:
                session.full_dataset_html = Markup(
                    '<div style="padding:10px 12px; background:#e2e3e5; border-left:6px solid #6c757d; border-radius:4px;">'
                    '<strong>No uploaded CSV columns are available yet.</strong>'
                    '</div>'
                )


    def action_read_columns(self):
        for session in self:
            text = session._read_csv_text()
            reader = csv.DictReader(io.StringIO(text))

            headers = reader.fieldnames or []
            if not headers:
                raise UserError(_('No CSV headers were found. Please check the file.'))

            first_row = next(reader, {}) or {}

            commands = [(5, 0, 0)]
            for sequence, header in enumerate(headers, start=1):
                target = session._auto_match_target(header)
                commands.append((0, 0, {
                    'sequence': sequence,
                    'source_column': header,
                    'target_field': target,
                    'active': target != '__ignore__',
                    'sample_value': (first_row.get(header) or '')[:200],
                }))

            session.write({
                'mapping_line_ids': commands,
                'state': 'mapped',
                'result_text': _(
                    'Columns read successfully. Review the Field Matching tab, then click Test Import.'
                ),
                'created_count': 0,
                'updated_count': 0,
                'skipped_count': 0,
                'tested_at': False,
                'imported_at': False,
            })

        return True

    def action_clear_mappings(self):
        self.write({
            'mapping_line_ids': [(5, 0, 0)],
            'state': 'draft',
            'result_text': False,
            'created_count': 0,
            'updated_count': 0,
            'skipped_count': 0,
            'tested_at': False,
            'imported_at': False,
        })
        return True

    def _build_mapped_import_file(self):
        self.ensure_one()

        active_mappings = self.mapping_line_ids.filtered(
            lambda line: line.active and line.target_field and line.target_field != '__ignore__'
        )

        if not active_mappings:
            return self.import_file, self.import_filename

        text = self._read_csv_text()
        reader = csv.DictReader(io.StringIO(text))

        source_rows = list(reader)

        mapped_targets = []
        for canonical_field in CANONICAL_FIELD_ORDER:
            if canonical_field in active_mappings.mapped('target_field'):
                # Translate canonical targets to the column names the selected
                # import engine reads (e.g. connector_direction -> direction).
                engine_column = engine_column_for(self.import_type, canonical_field)
                if engine_column not in mapped_targets:
                    mapped_targets.append(engine_column)

        if not mapped_targets:
            raise UserError(_('No active field matches were found. Please match at least manufacturer and mpn.'))

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=mapped_targets)
        writer.writeheader()

        issue_corrections = {}
        for issue in self.issue_line_ids.filtered(lambda issue: issue.corrected_value):
            issue_corrections[
                (
                    issue.row_number,
                    issue.source_column,
                    issue.target_field,
                )
            ] = issue.corrected_value

        for row_index, source_row in enumerate(source_rows, start=2):
            mapped_row = {target: '' for target in mapped_targets}

            for line in active_mappings.sorted('sequence'):
                original_value = source_row.get(line.source_column)
                issue_corrected_value = (
                    issue_corrections.get((row_index, line.source_column, line.target_field))
                    or ''
                ).strip()
                column_corrected_value = (line.corrected_value or '').strip()
                source_value = issue_corrected_value or column_corrected_value or original_value
                target = engine_column_for(self.import_type, line.target_field)

                if target not in mapped_row:
                    continue

                # If multiple source columns map to the same target, keep the first non-empty value.
                if not mapped_row[target] and source_value:
                    mapped_row[target] = source_value

            writer.writerow(mapped_row)

        mapped_text = output.getvalue()
        mapped_filename = 'mapped_' + (self.import_filename or 'import.csv')

        return base64.b64encode(mapped_text.encode('utf-8')), mapped_filename

    def _run_import_engine(self, dry_run):
        self.ensure_one()

        if not self.import_file:
            raise UserError(_('Please upload a CSV file first.'))

        mapped_file, mapped_filename = self._build_mapped_import_file()

        Wizard = self.env['av.product.import.wizard']

        wizard = Wizard.create({
            'import_type': self.import_type,
            'import_file': mapped_file,
            'import_filename': mapped_filename,
            'dry_run': dry_run,
        })

        wizard.action_run_import()

        raw_result_text = wizard.result_text or ''
        result_text = self._translate_engine_result_text(raw_result_text, dry_run)

        if self.mapping_line_ids:
            result_text = (
                'FIELD MATCHING USED\n'
                'Matched columns were converted to AV Library import fields before processing.\n\n'
                + result_text
            )

        self.write({
            'result_text': result_text,
            'created_count': self._parse_count(raw_result_text, 'Created'),
            'updated_count': self._parse_count(raw_result_text, 'Updated'),
            'skipped_count': self._parse_count(raw_result_text, 'Skipped'),
        })

        self._rebuild_result_lines(raw_result_text)
        self._rebuild_issue_lines()
        return result_text


    def _rebuild_issue_lines(self):
        Issue = self.env['av.library.import.issue']

        valid_connector_directions = {
            'input',
            'output',
            'bidirectional',
            'not_applicable',
        }

        for session in self:
            previous_corrections = {}
            for issue in session.issue_line_ids.filtered(lambda issue: issue.corrected_value):
                previous_corrections[
                    (
                        issue.row_number,
                        issue.source_column,
                        issue.target_field,
                        issue.original_value,
                    )
                ] = issue.corrected_value

            session.issue_line_ids.unlink()

            if not session.import_file or not session.mapping_line_ids:
                continue

            text = session._read_csv_text()
            reader = csv.DictReader(io.StringIO(text))
            source_rows = list(reader)

            active_mappings = session.mapping_line_ids.filtered(
                lambda line: line.active and line.target_field and line.target_field != '__ignore__'
            )

            connector_direction_maps = active_mappings.filtered(
                lambda line: line.target_field == 'connector_direction'
            )

            if not connector_direction_maps:
                continue

            manufacturer_maps = active_mappings.filtered(lambda line: line.target_field == 'manufacturer')
            mpn_maps = active_mappings.filtered(lambda line: line.target_field == 'mpn')
            product_name_maps = active_mappings.filtered(lambda line: line.target_field == 'product_name')

            def first_value(row, mappings):
                for mapping in mappings.sorted('sequence'):
                    value = row.get(mapping.source_column)
                    if value:
                        return value
                return ''

            for index, source_row in enumerate(source_rows, start=2):
                manufacturer = first_value(source_row, manufacturer_maps)
                mpn = first_value(source_row, mpn_maps)
                product_name = first_value(source_row, product_name_maps)

                record_key_parts = [part for part in [manufacturer, mpn or product_name] if part]
                record_key = ' / '.join(record_key_parts) if record_key_parts else 'CSV row %s' % index

                for mapping in connector_direction_maps.sorted('sequence'):
                    original_value = (source_row.get(mapping.source_column) or '').strip()
                    normalized = original_value.lower().replace('-', '_').replace(' ', '_')

                    if original_value and normalized not in valid_connector_directions:
                        previous_corrected_value = previous_corrections.get(
                            (
                                index,
                                mapping.source_column,
                                mapping.target_field,
                                original_value,
                            ),
                            '',
                        )
                        corrected_normalized = (
                            previous_corrected_value
                            .strip()
                            .lower()
                            .replace('-', '_')
                            .replace(' ', '_')
                        )

                        if previous_corrected_value and corrected_normalized in valid_connector_directions:
                            severity = 'green'
                            message = 'Fixed - row-level correction will be used during import.'
                        else:
                            severity = 'red'
                            message = 'Invalid connector direction. Use input, output, bidirectional, or not_applicable.'

                        Issue.create({
                            'session_id': session.id,
                            'row_number': index,
                            'record_key': record_key,
                            'source_column': mapping.source_column,
                            'target_field': mapping.target_field,
                            'original_value': original_value,
                            'corrected_value': previous_corrected_value or False,
                            'severity': severity,
                            'message': message,
                            'correction_type': 'selection',
                            'allowed_values': 'input, output, bidirectional, not_applicable',
                        })


    def _rebuild_result_lines(self, raw_result_text=None):
        ResultLine = self.env['av.library.import.result.line']

        for session in self:
            session.result_line_ids.unlink()

            text = raw_result_text or session.result_text or ''
            sequence = 10

            for raw_line in text.splitlines():
                line = (raw_line or '').strip()
                if not line:
                    continue

                lower = line.lower()

                is_action_line = (
                    line.startswith('TEST row')
                    or line.startswith('IMPORT row')
                    or line.startswith('DRY RUN row')
                    or line.startswith('SKIPPED')
                    or line.startswith('REVIEW row')
                    or line.startswith('ERROR')
                    or line.startswith('FAILED')
                )

                if not is_action_line:
                    continue

                if 'product connector' in lower or 'connector' in lower:
                    area = 'connector'
                elif 'vendor pricing' in lower:
                    area = 'vendor_pricing'
                elif 'vendor' in lower:
                    area = 'vendor'
                elif 'product document' in lower or 'document' in lower:
                    area = 'document'
                elif 'product' in lower:
                    area = 'product'
                else:
                    area = 'general'

                if any(word in lower for word in ['error', 'failed', 'invalid', 'cannot import', 'blocking', 'missing required']):
                    status = 'red'
                    action = 'error'
                elif 'skipped' in lower or 'would skip' in lower:
                    status = 'red'
                    action = 'skip'
                elif any(word in lower for word in ['review', 'warning', 'suspect']):
                    status = 'yellow'
                    action = 'review'
                elif 'would create' in lower or 'created' in lower:
                    status = 'green'
                    action = 'create'
                elif 'would update' in lower or 'updated' in lower:
                    status = 'green'
                    action = 'update'
                else:
                    status = 'neutral'
                    action = 'no_change'

                row_number = 0
                import re
                match = re.search(r'row\s+(\d+)', lower)
                if match:
                    row_number = int(match.group(1))

                ResultLine.create({
                    'session_id': session.id,
                    'sequence': sequence,
                    'row_number': row_number,
                    'area': area,
                    'status': status,
                    'action': action,
                    'message': line,
                })
                sequence += 10


    def _human_result_intro(self, dry_run, result_text):
        created = self._parse_count(result_text, 'Created')
        updated = self._parse_count(result_text, 'Updated')
        skipped = self._parse_count(result_text, 'Skipped')

        if dry_run:
            if skipped:
                recommendation = (
                    'Review the skipped rows before importing. '
                    'Usually skipped rows mean the CSV is missing required data or has invalid values.'
                )
            elif created == 0 and updated == 0:
                recommendation = (
                    'The test completed, but no records would be created or updated. '
                    'Check that the field matches are correct and that the CSV has data rows.'
                )
            else:
                recommendation = (
                    'If these planned changes look correct, click 3. Import to write them to the database.'
                )

            return (
                'TEST IMPORT COMPLETE — no database changes were made.\n\n'
                f'What this means:\n'
                f'- Created: {created} record(s) would be created.\n'
                f'- Updated: {updated} existing record(s) would be updated.\n'
                f'- Skipped: {skipped} row/action(s) would be skipped.\n\n'
                f'Recommendation:\n'
                f'{recommendation}\n\n'
                'Detailed test results:\n'
            )

        return (
            'IMPORT COMPLETE — database changes were saved.\n\n'
            f'What happened:\n'
            f'- Created: {created} record(s) were created.\n'
            f'- Updated: {updated} existing record(s) were updated.\n'
            f'- Skipped: {skipped} row/action(s) were skipped.\n\n'
            'Detailed import results:\n'
        )

    def _translate_engine_result_text(self, result_text, dry_run):
        text = result_text or ''

        if dry_run:
            text = text.replace('DRY RUN COMPLETE — no database changes were saved.', 'Raw engine result:')
            text = text.replace('DRY RUN row', 'TEST row')
            text = text.replace('would create', 'would create')
            text = text.replace('would update', 'would update')
        else:
            text = text.replace('DRY RUN row', 'IMPORT row')

        return self._human_result_intro(dry_run, text) + text

    def action_test_import(self):
        for session in self:
            try:
                # Test Import is a dry run, so rolling back to the savepoint
                # only discards transient wizard data. Keeping the 'failed'
                # state lets the form show the "Import Failed" panel instead
                # of the write being rolled back together with the error.
                with self.env.cr.savepoint():
                    if not session.mapping_line_ids:
                        session.action_read_columns()

                    session._run_import_engine(dry_run=True)
                session.write({
                    'state': 'tested',
                    'tested_at': fields.Datetime.now(),
                })
            except (UserError, ValueError) as exc:
                session.write({
                    'state': 'failed',
                    'result_text': str(exc),
                })

        return True

    def action_confirm_import(self):
        for session in self:
            if session.state != 'tested':
                raise UserError(_('Please run Test Import successfully before importing.'))

            try:
                session.with_context(
                    av_price_source='legacy_import',
                    av_price_source_ref=getattr(session, 'display_name', False) or 'Import Session',
                )._run_import_engine(dry_run=False)
                session.write({
                    'state': 'imported',
                    'imported_at': fields.Datetime.now(),
                })
            except Exception as exc:
                session.write({
                    'state': 'failed',
                    'result_text': str(exc),
                })
                raise

        return True

    def action_reset_to_draft(self):
        self.write({
            'state': 'draft',
            'result_text': False,
            'created_count': 0,
            'updated_count': 0,
            'skipped_count': 0,
            'tested_at': False,
            'imported_at': False,
        })
        return True


class AvLibraryImportSessionFieldMap(models.Model):
    _name = 'av.library.import.session.field.map'
    _description = 'AV Library Import Session Field Match'
    _order = 'session_id, sequence, id'

    session_id = fields.Many2one(
        'av.library.import.session',
        string='Import Session',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    source_column = fields.Char(string='Source Column', required=True)
    target_field = fields.Selection(
        TARGET_FIELD_SELECTION,
        string='AV Library Field',
        default='__ignore__',
        required=True,
    )
    sample_value = fields.Char(string='Original Sample Value', readonly=True)
    corrected_value = fields.Char(
        string='Corrected / Override Value',
        help='Optional. If filled in, this value is used for this mapped column during Test Import and Confirm Import.',
    )

    review_status = fields.Selection([
        ('green', 'Green'),
        ('yellow', 'Yellow'),
        ('red', 'Red'),
        ('neutral', 'Neutral'),
    ], string='Review Status', compute='_compute_review_status')
    review_message = fields.Char(string='Status / Meaning', compute='_compute_review_status')


    def _compute_review_status(self):
        field_areas = {
            'manufacturer': 'product',
            'mpn': 'product',
            'product_name': 'product',
            'equipment_type': 'product',
            'short_description': 'product',
            'datasheet_url': 'product',
            'support_url': 'product',

            'vendor': 'vendor',
            'vendor_sku': 'vendor_pricing',
            'dealer_cost': 'vendor_pricing',
            'prompt_pay_cost': 'vendor_pricing',
            'map_price': 'vendor_pricing',
            'msrp': 'vendor_pricing',
            'registration_price': 'vendor_pricing',
            'availability': 'vendor_pricing',
            'lead_time_days': 'vendor_pricing',
            'moq': 'vendor_pricing',

            'document_name': 'document',
            'document_type': 'document',
            'document_visibility': 'document',
            'document_url': 'document',
            'attachment_filename': 'document',

            'connector_type': 'connector',
            'connector_direction': 'connector',
            'connector_quantity': 'connector',
            'connector_notes': 'connector',
        }

        optional_blank_fields = {
            'registration_price',
            'attachment_filename',
            'availability',
            'lead_time_days',
            'prompt_pay_cost',
            'connector_quantity',
        }

        valid_connector_directions = {
            'input', 'output', 'bidirectional', 'not_applicable',
            'in', 'out', 'both', 'bi', 'na', 'n_a', 'n/a',
            'none', 'unspecified',
        }

        for line in self:
            source = (line.source_column or '').strip()
            key = source.lower()
            sample = ((line.corrected_value or line.sample_value) or '').strip()
            target = line.target_field

            line.review_status = 'neutral'
            line.review_message = 'Neutral - read from CSV, not directly tied to a Tab 1 action.'

            if not line.active:
                line.review_status = 'neutral'
                line.review_message = 'Ignored - this CSV column is not being imported.'
                continue

            if not source:
                line.review_status = 'red'
                line.review_message = 'Red - missing CSV column name.'
                continue

            if not target:
                line.review_status = 'yellow'
                line.review_message = 'Yellow - this column needs a field match.'
                continue

            if key == 'connector_direction':
                normalized = sample.lower().replace('-', '_').replace(' ', '_')
                if sample and normalized not in valid_connector_directions:
                    line.review_status = 'red'
                    line.review_message = 'Red - invalid connector direction. Use input, output, bidirectional, or not_applicable.'
                    continue

            if not sample and key in optional_blank_fields:
                line.review_status = 'neutral'
                line.review_message = 'Neutral - optional field is blank.'
                continue

            if not sample:
                line.review_status = 'yellow'
                line.review_message = 'Yellow - active field is blank; review before importing.'
                continue

            area = field_areas.get(key)

            # Tab 2 is field-by-field review.
            # Do NOT inherit green/yellow/red from Tab 1 summary areas.
            # Most valid/read CSV fields should remain neutral unless this exact field
            # has a problem or belongs to a blocked field group.
            #
            # NOTE:
            # Do not inspect session.result_line_ids here. Those are Tab 1 result rows
            # and do not have source_column/sample_value fields.

            invalid_connector_direction = False
            connector_direction_lines = self.env['av.library.import.session.field.map']
            if line.session_id:
                connector_direction_lines = line.session_id.mapping_line_ids.filtered(
                    lambda l:
                        (l.source_column or '').strip().lower() == 'connector_direction'
                        and ((l.corrected_value or l.sample_value) or '').strip()
                )

            for direction_line in connector_direction_lines:
                direction_value = (
                    ((direction_line.corrected_value or direction_line.sample_value) or '')
                    .strip()
                    .lower()
                    .replace('-', '_')
                    .replace(' ', '_')
                )
                if direction_value and direction_value not in valid_connector_directions:
                    invalid_connector_direction = True
                    break

            if key == 'connector_direction' and invalid_connector_direction:
                line.review_status = 'red'
                line.review_message = 'Red - invalid connector direction. Use input, output, bidirectional, or not_applicable.'
            else:
                # Targeted green anchor fields.
                # These identify the records that Tab 1 says would be created/updated.
                # Do not mark every field in the area green.
                green_areas = set()
                if line.session_id:
                    for result in line.session_id.result_line_ids:
                        if result.status == 'green' and result.area:
                            green_areas.add(result.area)

                green_anchor_fields_by_area = {
                    'product': {'mpn', 'product_name'},
                    'vendor_pricing': {'vendor_sku'},
                    'document': {'document_name'},
                }

                if area in green_areas and key in green_anchor_fields_by_area.get(area, set()):
                    line.review_status = 'green'
                    line.review_message = 'Green - anchor field for a Tab 1 create/update action.'
                else:
                    line.review_status = 'neutral'
                    line.review_message = 'Neutral - valid/read data; no direct field-level change or problem.'

class AvLibraryImportResultLine(models.Model):
    _name = 'av.library.import.result.line'
    _description = 'AV Library Import Result Line'
    _order = 'session_id, sequence, id'

    session_id = fields.Many2one(
        'av.library.import.session',
        string='Import Session',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    row_number = fields.Integer(string='CSV Row', readonly=True)
    area = fields.Selection([
        ('general', 'General'),
        ('product', 'Product'),
        ('vendor', 'Vendor'),
        ('vendor_pricing', 'Vendor Pricing'),
        ('document', 'Document'),
        ('connector', 'Connector'),
    ], string='Area', readonly=True)
    status = fields.Selection([
        ('green', 'Green'),
        ('yellow', 'Yellow'),
        ('red', 'Red'),
        ('neutral', 'Neutral'),
    ], string='Status', readonly=True)
    action = fields.Selection([
        ('create', 'Create'),
        ('update', 'Update'),
        ('skip', 'Skip'),
        ('review', 'Review'),
        ('error', 'Error'),
        ('no_change', 'No Change'),
    ], string='Action', readonly=True)
    message = fields.Char(string='Message', readonly=True)

