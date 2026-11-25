import base64
import csv
import io

from odoo import fields, models, _
from odoo.exceptions import UserError


class AvProductImportWizard(models.TransientModel):
    _name = 'av.product.import.wizard'
    _description = 'AV Product Import Wizard'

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
        default='products',
    )
    import_file = fields.Binary(string='CSV File', required=True)
    import_filename = fields.Char(string='Filename')
    dry_run = fields.Boolean(
        string='Dry Run Only',
        default=True,
        help='Preview what would be created or updated without saving changes.'
    )
    result_text = fields.Text(string='Import Results', readonly=True)

    def _clean(self, value):
        return (value or '').strip()

    def _parse_float(self, value, default=0.0):
        value = self._clean(value)
        if not value:
            return default
        value = value.replace('$', '').replace(',', '')
        try:
            return float(value)
        except ValueError:
            return default


    def _normalize_connector_direction(self, value):
        """Normalize connector direction values.

        Direction means input/output/bidirectional/not_applicable.
        It does not mean signal type or role. Values like network, Dante,
        control, audio, and video belong in connector_notes or future role fields.
        """
        direction = self._clean(value).lower().replace('-', '_').replace(' ', '_')
        aliases = {
            '': '',
            'in': 'input',
            'input': 'input',
            'out': 'output',
            'output': 'output',
            'bi': 'bidirectional',
            'both': 'bidirectional',
            'bidirectional': 'bidirectional',
            'bi_directional': 'bidirectional',
            'n/a': 'not_applicable',
            'na': 'not_applicable',
            'n_a': 'not_applicable',
            'none': 'not_applicable',
            'not_applicable': 'not_applicable',
            'unspecified': 'not_applicable',
        }
        return aliases.get(direction, direction)


    def _normalize_lifecycle_status(self, value):
        """Return a valid av_lifecycle_status key, or False if blank/invalid."""
        status = self._clean(value).lower()
        if status in {'active', 'deprecated', 'discontinued'}:
            return status
        return False

    def _find_existing_connector(self, ProductConnector, product, connector_type, direction, touched_ids):
        """Find the connector line a CSV row should update.

        Exact match on product + connector type + direction first. If none,
        fall back to a single line for the same product + connector type whose
        direction is a placeholder/legacy value (not input/output/bidirectional),
        so that correcting a direction updates that line instead of creating a
        duplicate. Lines already matched or created in this run are excluded
        from the fallback so separate rows never collapse into one line.
        """
        base_domain = [
            ('product_template_id', '=', product.id),
            ('connector_type_id', '=', connector_type.id),
        ]
        # Exact match keeps the original behaviour unchanged.
        connector = ProductConnector.search(base_domain + [('direction', '=', direction)], limit=1)
        if connector:
            return connector

        candidates = ProductConnector.search(
            base_domain + [
                ('id', 'not in', list(touched_ids)),
                ('direction', 'not in', ['input', 'output', 'bidirectional']),
            ],
            limit=2,
        )
        if len(candidates) == 1:
            return candidates
        return ProductConnector.browse()

    def _parse_int(self, value, default=0):
        value = self._clean(value)
        if not value:
            return default
        try:
            return int(float(value))
        except ValueError:
            return default

    def _parse_bool(self, value):
        value = self._clean(value).lower()
        return value in {'true', 'yes', 'y', '1', 'x'}

    def _field_exists(self, model, field_name):
        return field_name in model._fields

    def _get_reader(self):
        self.ensure_one()

        if not self.import_file:
            raise UserError(_('Please upload a CSV file first.'))

        filename = self.import_filename or ''
        if filename and not filename.lower().endswith('.csv'):
            raise UserError(_('This wizard currently supports CSV files only. Please upload a .csv file.'))

        try:
            decoded = base64.b64decode(self.import_file)
            text = decoded.decode('utf-8-sig')
        except Exception as exc:
            raise UserError(_('Could not read the uploaded CSV file: %s') % exc)

        return csv.DictReader(io.StringIO(text))

    def _return_wizard(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'av.product.import.wizard',
            'view_mode': 'form',
            'res_id': self.id,
            'target': 'new',
        }

    def action_run_import(self):
        self.ensure_one()
        # Tag vendor price changes in price history (av.vendor.price.history).
        self = self.with_context(
            av_price_source='legacy_import',
            av_price_source_ref=self.import_filename or 'Legacy CSV import',
        )

        if self.import_type == 'full_library':
            return self._run_full_library_import()

        if self.import_type == 'products':
            return self._run_product_import()

        if self.import_type == 'vendor_pricing':
            return self._run_vendor_pricing_import()

        if self.import_type == 'product_documents':
            return self._run_product_documents_import()

        if self.import_type == 'product_connectors':
            return self._run_product_connectors_import()

        raise UserError(_('Unknown import type.'))

    def _summary(self, import_label, created, updated, skipped, notes):
        mode = 'DRY RUN COMPLETE — no database changes were saved.' if self.dry_run else 'IMPORT COMPLETE — database changes were saved.'

        summary = [
            mode,
            '',
            f'Import Type: {import_label}',
            '',
            f'Created: {created}',
            f'Updated: {updated}',
            f'Skipped: {skipped}',
            '',
            'Details:',
            *notes,
        ]

        self.result_text = '\n'.join(summary)
        return self._return_wizard()

    def _run_product_import(self):
        Product = self.env['product.template']
        Manufacturer = self.env['av.manufacturer']
        EquipmentType = self.env['av.equipment.type']

        reader = self._get_reader()

        required_columns = {'manufacturer', 'mpn', 'product_name'}
        actual_columns = set(reader.fieldnames or [])

        missing_columns = sorted(required_columns - actual_columns)
        if missing_columns:
            raise UserError(_('Missing required CSV column(s): %s') % ', '.join(missing_columns))

        created = 0
        updated = 0
        skipped = 0
        notes = []

        for row_number, row in enumerate(reader, start=2):
            manufacturer_name = self._clean(row.get('manufacturer'))
            mpn = self._clean(row.get('mpn'))
            product_name = self._clean(row.get('product_name'))

            if not manufacturer_name or not mpn or not product_name:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: missing manufacturer, mpn, or product_name")
                continue

            manufacturer = Manufacturer.search([('name', '=', manufacturer_name)], limit=1)

            if not manufacturer and self.dry_run:
                notes.append(f"DRY RUN row {row_number}: would create manufacturer: {manufacturer_name}")
            elif not manufacturer:
                manufacturer = Manufacturer.create({'name': manufacturer_name})
                notes.append(f"CREATED manufacturer: {manufacturer_name}")

            equipment_type_name = self._clean(row.get('equipment_type'))
            equipment_type = False

            if equipment_type_name:
                equipment_type = EquipmentType.search([('name', '=', equipment_type_name)], limit=1)

                if not equipment_type and self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create equipment type: {equipment_type_name}")
                elif not equipment_type:
                    equipment_type = EquipmentType.create({'name': equipment_type_name})
                    notes.append(f"CREATED equipment type: {equipment_type_name}")

            product = False
            if manufacturer:
                product = Product.search([
                    ('av_manufacturer_id', '=', manufacturer.id),
                    ('av_mpn', '=', mpn),
                ], limit=1)

            vals = {
                'name': product_name,
                'av_mpn': mpn,
                'sale_ok': True,
                'purchase_ok': True,
            }

            if manufacturer:
                vals['av_manufacturer_id'] = manufacturer.id

            if equipment_type:
                vals['av_equipment_type_id'] = equipment_type.id

            optional_char_fields = {
                'av_customer_descriptor': 'customer_descriptor',
                'av_short_description': 'short_description',
                'av_datasheet_url': 'datasheet_url',
                'av_support_url': 'support_url',
                'av_lifecycle_status': 'lifecycle_status',
                'av_import_source': 'import_source',
                'av_import_notes': 'import_notes',
            }

            for field_name, column_name in optional_char_fields.items():
                if field_name == 'av_lifecycle_status':
                    continue
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    vals[field_name] = self._clean(row.get(column_name))

            if 'lifecycle_status' in actual_columns and self._clean(row.get('lifecycle_status')):
                lifecycle_status = self._normalize_lifecycle_status(row.get('lifecycle_status'))
                if lifecycle_status:
                    vals['av_lifecycle_status'] = lifecycle_status
                else:
                    notes.append(f"REVIEW row {row_number}: lifecycle_status '{self._clean(row.get('lifecycle_status'))}' not recognised (use active, deprecated, or discontinued); left unchanged for {manufacturer_name} {mpn}")

            optional_float_fields = {
                'av_width_in': 'width_in',
                'av_width_cm': 'width_cm',
                'av_height_in': 'height_in',
                'av_height_cm': 'height_cm',
                'av_depth_in': 'depth_in',
                'av_depth_cm': 'depth_cm',
                'av_weight_lb': 'weight_lb',
                'av_weight_kg': 'weight_kg',
                'av_power_draw_watts': 'power_draw_watts',
                'av_rack_units': 'rack_units',
                'av_poe_wattage': 'poe_wattage',
            }

            for field_name, column_name in optional_float_fields.items():
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    vals[field_name] = self._parse_float(row.get(column_name))

            optional_int_fields = {
                'av_network_port_count': 'network_port_count',
            }

            for field_name, column_name in optional_int_fields.items():
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    vals[field_name] = self._parse_int(row.get(column_name))

            optional_bool_fields = {
                'av_networked': 'networked',
                'av_poe_powered': 'poe_powered',
                'av_dante_enabled': 'dante_enabled',
                'av_ndi_enabled': 'ndi_enabled',
                'av_redundant_psu': 'redundant_psu',
                'av_cooling_required': 'cooling_required',
                'av_proposal_visible': 'proposal_visible',
            }

            for field_name, column_name in optional_bool_fields.items():
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    vals[field_name] = self._parse_bool(row.get(column_name))

            if self._field_exists(Product, 'av_last_imported') and not self.dry_run:
                vals['av_last_imported'] = fields.Datetime.now()

            if product:
                updated += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would update product: {manufacturer_name} {mpn}")
                else:
                    product.write(vals)
                    notes.append(f"UPDATED row {row_number}: {manufacturer_name} {mpn}")
            else:
                created += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create product: {manufacturer_name} {mpn}")
                else:
                    Product.create(vals)
                    notes.append(f"CREATED row {row_number}: {manufacturer_name} {mpn}")

        return self._summary('Products', created, updated, skipped, notes)

    def _run_vendor_pricing_import(self):
        Product = self.env['product.template']
        Manufacturer = self.env['av.manufacturer']
        VendorPricing = self.env['av.vendor.pricing']
        Partner = self.env['res.partner']

        reader = self._get_reader()

        required_columns = {'manufacturer', 'mpn', 'vendor', 'vendor_sku'}
        actual_columns = set(reader.fieldnames or [])

        missing_columns = sorted(required_columns - actual_columns)
        if missing_columns:
            raise UserError(_('Missing required CSV column(s): %s') % ', '.join(missing_columns))

        created = 0
        updated = 0
        skipped = 0
        notes = []

        for row_number, row in enumerate(reader, start=2):
            manufacturer_name = self._clean(row.get('manufacturer'))
            mpn = self._clean(row.get('mpn'))
            vendor_name = self._clean(row.get('vendor'))
            vendor_sku = self._clean(row.get('vendor_sku'))

            if not manufacturer_name or not mpn or not vendor_name or not vendor_sku:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: missing manufacturer, mpn, vendor, or vendor_sku")
                continue

            manufacturer = Manufacturer.search([('name', '=', manufacturer_name)], limit=1)

            if not manufacturer:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: manufacturer not found: {manufacturer_name}")
                continue

            product = Product.search([
                ('av_manufacturer_id', '=', manufacturer.id),
                ('av_mpn', '=', mpn),
            ], limit=1)

            if not product:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: product not found: {manufacturer_name} {mpn}")
                continue

            vendor = Partner.search([
                ('name', '=', vendor_name),
                ('supplier_rank', '>', 0),
            ], limit=1)

            if not vendor and self.dry_run:
                notes.append(f"DRY RUN row {row_number}: would create vendor: {vendor_name}")
            elif not vendor:
                vendor = Partner.create({
                    'name': vendor_name,
                    'supplier_rank': 1,
                })
                notes.append(f"CREATED vendor: {vendor_name}")

            pricing = False
            if vendor:
                pricing = VendorPricing.search([
                    ('product_template_id', '=', product.id),
                    ('vendor_id', '=', vendor.id),
                    ('vendor_sku', '=', vendor_sku),
                ], limit=1)

            vals = {
                'product_template_id': product.id,
                'vendor_sku': vendor_sku,
            }

            if vendor:
                vals['vendor_id'] = vendor.id

            optional_float_fields = {
                'dealer_cost': 'dealer_cost',
                'prompt_pay_cost': 'prompt_pay_cost',
                'map_price': 'map_price',
                'msrp': 'msrp',
                'registration_price': 'registration_price',
            }

            for field_name, column_name in optional_float_fields.items():
                if self._field_exists(VendorPricing, field_name) and column_name in actual_columns:
                    vals[field_name] = self._parse_float(row.get(column_name))

            optional_int_fields = {
                'lead_time_days': 'lead_time_days',
                'moq': 'moq',
            }

            for field_name, column_name in optional_int_fields.items():
                if self._field_exists(VendorPricing, field_name) and column_name in actual_columns:
                    vals[field_name] = self._parse_int(row.get(column_name))

            optional_char_fields = {
                'availability': 'availability',
                'notes': 'notes',
                'import_source': 'import_source',
                'import_notes': 'import_notes',
            }

            for field_name, column_name in optional_char_fields.items():
                if self._field_exists(VendorPricing, field_name) and column_name in actual_columns:
                    vals[field_name] = self._clean(row.get(column_name))

            if self._field_exists(VendorPricing, 'last_imported') and not self.dry_run:
                vals['last_imported'] = fields.Datetime.now()

            if pricing:
                updated += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would update vendor pricing: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")
                else:
                    pricing.write(vals)
                    notes.append(f"UPDATED row {row_number}: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")
            else:
                created += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create vendor pricing: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")
                else:
                    VendorPricing.create(vals)
                    notes.append(f"CREATED row {row_number}: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")

        return self._summary('Vendor Pricing', created, updated, skipped, notes)

    def _run_product_documents_import(self):
        Product = self.env['product.template']
        Manufacturer = self.env['av.manufacturer']
        ProductDocument = self.env['av.product.document']

        valid_document_types = {
            'datasheet',
            'manual',
            'firmware',
            'cad',
            'image',
            'marketing',
            'other',
        }

        valid_visibility_values = {
            'internal',
            'vendor',
            'client',
        }

        reader = self._get_reader()

        required_columns = {'manufacturer', 'mpn', 'document_name'}
        actual_columns = set(reader.fieldnames or [])

        missing_columns = sorted(required_columns - actual_columns)
        if missing_columns:
            raise UserError(_('Missing required CSV column(s): %s') % ', '.join(missing_columns))

        created = 0
        updated = 0
        skipped = 0
        notes = []

        for row_number, row in enumerate(reader, start=2):
            manufacturer_name = self._clean(row.get('manufacturer'))
            mpn = self._clean(row.get('mpn'))
            document_name = self._clean(row.get('document_name'))
            document_type = self._clean(row.get('document_type') or 'datasheet').lower()
            visibility = self._clean(row.get('visibility') or 'internal').lower()
            url = self._clean(row.get('url'))
            attachment_filename = self._clean(row.get('attachment_filename'))
            notes_value = self._clean(row.get('notes'))

            if not manufacturer_name or not mpn or not document_name:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: missing manufacturer, mpn, or document_name")
                continue

            if document_type not in valid_document_types:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: invalid document_type '{document_type}' for {manufacturer_name} {mpn} / {document_name}")
                continue

            if visibility not in valid_visibility_values:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: invalid visibility '{visibility}' for {manufacturer_name} {mpn} / {document_name}")
                continue

            manufacturer = Manufacturer.search([('name', '=', manufacturer_name)], limit=1)

            if not manufacturer:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: manufacturer not found: {manufacturer_name}")
                continue

            product = Product.search([
                ('av_manufacturer_id', '=', manufacturer.id),
                ('av_mpn', '=', mpn),
            ], limit=1)

            if not product:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: product not found: {manufacturer_name} {mpn}")
                continue

            domain = [
                ('product_tmpl_id', '=', product.id),
                ('name', '=', document_name),
            ]

            if url:
                domain.append(('url', '=', url))

            document = ProductDocument.search(domain, limit=1)

            vals = {
                'product_tmpl_id': product.id,
                'name': document_name,
                'document_type': document_type,
                'visibility': visibility,
            }

            # Only overwrite optional values when the CSV actually has the column.
            if 'url' in actual_columns:
                vals['url'] = url
            if 'attachment_filename' in actual_columns:
                vals['attachment_filename'] = attachment_filename
            if 'notes' in actual_columns:
                vals['notes'] = notes_value

            if document:
                updated += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would update product document: {manufacturer_name} {mpn} / {document_name}")
                else:
                    document.write(vals)
                    notes.append(f"UPDATED row {row_number}: {manufacturer_name} {mpn} / {document_name}")
            else:
                created += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create product document: {manufacturer_name} {mpn} / {document_name}")
                else:
                    ProductDocument.create(vals)
                    notes.append(f"CREATED row {row_number}: {manufacturer_name} {mpn} / {document_name}")

        return self._summary('Product Documents', created, updated, skipped, notes)

    def _run_product_connectors_import(self):
        Product = self.env['product.template']
        Manufacturer = self.env['av.manufacturer']
        ConnectorType = self.env['av.connector.type']
        ProductConnector = self.env['av.product.connector']

        valid_directions = {'input', 'output', 'bidirectional', 'not_applicable'}

        reader = self._get_reader()

        required_columns = {'manufacturer', 'mpn', 'connector_type', 'direction'}
        actual_columns = set(reader.fieldnames or [])

        missing_columns = sorted(required_columns - actual_columns)
        if missing_columns:
            raise UserError(_('Missing required CSV column(s): %s') % ', '.join(missing_columns))

        created = 0
        updated = 0
        skipped = 0
        notes = []
        touched_connector_ids = set()

        for row_number, row in enumerate(reader, start=2):
            manufacturer_name = self._clean(row.get('manufacturer'))
            mpn = self._clean(row.get('mpn'))
            connector_type_name = self._clean(row.get('connector_type'))
            direction = self._normalize_connector_direction(row.get('direction'))
            quantity = self._parse_int(row.get('quantity'), default=1)
            notes_value = self._clean(row.get('notes'))

            if quantity <= 0:
                quantity = 1

            if not manufacturer_name or not mpn or not connector_type_name or not direction:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: missing manufacturer, mpn, connector_type, or direction")
                continue

            if direction not in valid_directions:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: invalid connector direction '{direction}' for {manufacturer_name} {mpn} / {connector_type_name}")
                continue

            manufacturer = Manufacturer.search([('name', '=', manufacturer_name)], limit=1)

            if not manufacturer:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: manufacturer not found: {manufacturer_name}")
                continue

            product = Product.search([
                ('av_manufacturer_id', '=', manufacturer.id),
                ('av_mpn', '=', mpn),
            ], limit=1)

            if not product:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: product not found: {manufacturer_name} {mpn}")
                continue

            connector_type = ConnectorType.search([
                ('name', '=', connector_type_name),
            ], limit=1)

            if not connector_type and self.dry_run:
                notes.append(f"DRY RUN row {row_number}: would create connector type: {connector_type_name}")
            elif not connector_type:
                connector_type = ConnectorType.create({
                    'name': connector_type_name,
                })
                notes.append(f"CREATED connector type: {connector_type_name}")

            connector = False
            if connector_type:
                connector = self._find_existing_connector(
                    ProductConnector, product, connector_type, direction, touched_connector_ids
                )
                if connector:
                    touched_connector_ids.add(connector.id)

            vals = {
                'product_template_id': product.id,
                'direction': direction,
                'quantity': quantity,
            }

            if 'notes' in actual_columns:
                vals['notes'] = notes_value

            if connector_type:
                vals['connector_type_id'] = connector_type.id

            if connector:
                updated += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would update product connector: {manufacturer_name} {mpn} / {connector_type_name} / {direction}")
                else:
                    connector.write(vals)
                    notes.append(f"UPDATED row {row_number}: {manufacturer_name} {mpn} / {connector_type_name} / {direction}")
            else:
                created += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create product connector: {manufacturer_name} {mpn} / {connector_type_name} / {direction}")
                else:
                    new_connector = ProductConnector.create(vals)
                    touched_connector_ids.add(new_connector.id)
                    notes.append(f"CREATED row {row_number}: {manufacturer_name} {mpn} / {connector_type_name} / {direction}")

        return self._summary('Product Connectors', created, updated, skipped, notes)

    def _run_full_library_import(self):
        Product = self.env['product.template']
        Manufacturer = self.env['av.manufacturer']
        EquipmentType = self.env['av.equipment.type']
        VendorPricing = self.env['av.vendor.pricing']
        Partner = self.env['res.partner']
        ProductDocument = self.env['av.product.document']
        ConnectorType = self.env['av.connector.type']
        ProductConnector = self.env['av.product.connector']

        valid_document_types = {
            'datasheet',
            'manual',
            'firmware',
            'cad',
            'image',
            'marketing',
            'other',
        }

        valid_visibility_values = {
            'internal',
            'vendor',
            'client',
        }

        valid_directions = {'input', 'output', 'bidirectional', 'not_applicable'}

        reader = self._get_reader()

        required_columns = {'manufacturer', 'mpn'}
        actual_columns = set(reader.fieldnames or [])

        missing_columns = sorted(required_columns - actual_columns)
        if missing_columns:
            raise UserError(_('Missing required CSV column(s): %s') % ', '.join(missing_columns))

        created = 0
        updated = 0
        skipped = 0
        notes = []
        touched_connector_ids = set()

        for row_number, row in enumerate(reader, start=2):
            manufacturer_name = self._clean(row.get('manufacturer'))
            mpn = self._clean(row.get('mpn'))
            product_name = self._clean(row.get('product_name'))

            if not manufacturer_name or not mpn:
                skipped += 1
                notes.append(f"SKIPPED row {row_number}: missing manufacturer or mpn")
                continue

            manufacturer = Manufacturer.search([('name', '=', manufacturer_name)], limit=1)

            if not manufacturer and self.dry_run:
                notes.append(f"DRY RUN row {row_number}: would create manufacturer: {manufacturer_name}")
            elif not manufacturer:
                manufacturer = Manufacturer.create({'name': manufacturer_name})
                notes.append(f"CREATED manufacturer: {manufacturer_name}")

            product = False
            if manufacturer:
                product = Product.search([
                    ('av_manufacturer_id', '=', manufacturer.id),
                    ('av_mpn', '=', mpn),
                ], limit=1)

            if not product and not product_name:
                skipped += 1
                notes.append(
                    f"SKIPPED row {row_number}: product does not exist and product_name is blank for {manufacturer_name} {mpn}"
                )
                continue

            equipment_type_name = self._clean(row.get('equipment_type'))
            equipment_type = False

            if equipment_type_name:
                equipment_type = EquipmentType.search([('name', '=', equipment_type_name)], limit=1)

                if not equipment_type and self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create equipment type: {equipment_type_name}")
                elif not equipment_type:
                    equipment_type = EquipmentType.create({'name': equipment_type_name})
                    notes.append(f"CREATED equipment type: {equipment_type_name}")

            product_vals = {
                'av_mpn': mpn,
                'sale_ok': True,
                'purchase_ok': True,
            }

            if product_name:
                product_vals['name'] = product_name

            if manufacturer:
                product_vals['av_manufacturer_id'] = manufacturer.id

            if equipment_type:
                product_vals['av_equipment_type_id'] = equipment_type.id

            optional_char_fields = {
                'av_customer_descriptor': 'customer_descriptor',
                'av_short_description': 'short_description',
                'av_datasheet_url': 'datasheet_url',
                'av_support_url': 'support_url',
                'av_lifecycle_status': 'lifecycle_status',
                'av_import_source': 'import_source',
                'av_import_notes': 'import_notes',
            }

            for field_name, column_name in optional_char_fields.items():
                if field_name == 'av_lifecycle_status':
                    continue
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    product_vals[field_name] = self._clean(row.get(column_name))

            if 'lifecycle_status' in actual_columns and self._clean(row.get('lifecycle_status')):
                lifecycle_status = self._normalize_lifecycle_status(row.get('lifecycle_status'))
                if lifecycle_status:
                    product_vals['av_lifecycle_status'] = lifecycle_status
                else:
                    notes.append(f"REVIEW row {row_number}: lifecycle_status '{self._clean(row.get('lifecycle_status'))}' not recognised (use active, deprecated, or discontinued); left unchanged for {manufacturer_name} {mpn}")

            optional_float_fields = {
                'av_width_in': 'width_in',
                'av_width_cm': 'width_cm',
                'av_height_in': 'height_in',
                'av_height_cm': 'height_cm',
                'av_depth_in': 'depth_in',
                'av_depth_cm': 'depth_cm',
                'av_weight_lb': 'weight_lb',
                'av_weight_kg': 'weight_kg',
                'av_power_draw_watts': 'power_draw_watts',
                'av_rack_units': 'rack_units',
                'av_poe_wattage': 'poe_wattage',
            }

            for field_name, column_name in optional_float_fields.items():
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    product_vals[field_name] = self._parse_float(row.get(column_name))

            optional_int_fields = {
                'av_network_port_count': 'network_port_count',
            }

            for field_name, column_name in optional_int_fields.items():
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    product_vals[field_name] = self._parse_int(row.get(column_name))

            optional_bool_fields = {
                'av_networked': 'networked',
                'av_poe_powered': 'poe_powered',
                'av_dante_enabled': 'dante_enabled',
                'av_ndi_enabled': 'ndi_enabled',
                'av_redundant_psu': 'redundant_psu',
                'av_cooling_required': 'cooling_required',
                'av_proposal_visible': 'proposal_visible',
            }

            for field_name, column_name in optional_bool_fields.items():
                if self._field_exists(Product, field_name) and column_name in actual_columns:
                    product_vals[field_name] = self._parse_bool(row.get(column_name))

            if self._field_exists(Product, 'av_last_imported') and not self.dry_run:
                product_vals['av_last_imported'] = fields.Datetime.now()

            if product:
                updated += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would update product: {manufacturer_name} {mpn}")
                else:
                    product.write(product_vals)
                    notes.append(f"UPDATED product row {row_number}: {manufacturer_name} {mpn}")
            else:
                created += 1
                if self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create product: {manufacturer_name} {mpn}")
                else:
                    product = Product.create(product_vals)
                    notes.append(f"CREATED product row {row_number}: {manufacturer_name} {mpn}")

            if not product and self.dry_run:
                notes.append(
                    f"DRY RUN row {row_number}: related vendor/document/connector rows would be processed after product creation"
                )
                continue

            vendor_name = self._clean(row.get('vendor'))
            vendor_sku = self._clean(row.get('vendor_sku'))

            if vendor_name and vendor_sku:
                vendor = Partner.search([
                    ('name', '=', vendor_name),
                    ('supplier_rank', '>', 0),
                ], limit=1)

                if not vendor and self.dry_run:
                    notes.append(f"DRY RUN row {row_number}: would create vendor: {vendor_name}")
                elif not vendor:
                    vendor = Partner.create({
                        'name': vendor_name,
                        'supplier_rank': 1,
                    })
                    notes.append(f"CREATED vendor: {vendor_name}")

                pricing = False
                if vendor:
                    pricing = VendorPricing.search([
                        ('product_template_id', '=', product.id),
                        ('vendor_id', '=', vendor.id),
                        ('vendor_sku', '=', vendor_sku),
                    ], limit=1)

                pricing_vals = {
                    'product_template_id': product.id,
                    'vendor_sku': vendor_sku,
                }

                if vendor:
                    pricing_vals['vendor_id'] = vendor.id

                for field_name, column_name in {
                    'dealer_cost': 'dealer_cost',
                    'prompt_pay_cost': 'prompt_pay_cost',
                    'map_price': 'map_price',
                    'msrp': 'msrp',
                    'registration_price': 'registration_price',
                }.items():
                    if self._field_exists(VendorPricing, field_name) and column_name in actual_columns:
                        pricing_vals[field_name] = self._parse_float(row.get(column_name))

                for field_name, column_name in {
                    'lead_time_days': 'lead_time_days',
                    'moq': 'moq',
                }.items():
                    if self._field_exists(VendorPricing, field_name) and column_name in actual_columns:
                        pricing_vals[field_name] = self._parse_int(row.get(column_name))

                for field_name, column_name in {
                    'availability': 'availability',
                    'notes': 'vendor_notes',
                    'import_source': 'vendor_import_source',
                    'import_notes': 'vendor_import_notes',
                }.items():
                    if self._field_exists(VendorPricing, field_name) and column_name in actual_columns:
                        pricing_vals[field_name] = self._clean(row.get(column_name))

                if self._field_exists(VendorPricing, 'last_imported') and not self.dry_run:
                    pricing_vals['last_imported'] = fields.Datetime.now()

                if pricing:
                    updated += 1
                    if self.dry_run:
                        notes.append(f"DRY RUN row {row_number}: would update vendor pricing: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")
                    else:
                        pricing.write(pricing_vals)
                        notes.append(f"UPDATED vendor pricing row {row_number}: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")
                else:
                    created += 1
                    if self.dry_run:
                        notes.append(f"DRY RUN row {row_number}: would create vendor pricing: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")
                    else:
                        VendorPricing.create(pricing_vals)
                        notes.append(f"CREATED vendor pricing row {row_number}: {manufacturer_name} {mpn} / {vendor_name} / {vendor_sku}")

            document_name = self._clean(row.get('document_name'))

            if document_name:
                document_type = self._clean(row.get('document_type') or 'datasheet').lower()
                visibility = self._clean(
                    row.get('document_visibility') or row.get('visibility') or 'internal'
                ).lower()
                url = self._clean(row.get('document_url') or row.get('url'))
                attachment_filename = self._clean(row.get('attachment_filename'))
                document_notes = self._clean(row.get('document_notes') or row.get('notes'))

                if document_type not in valid_document_types:
                    skipped += 1
                    notes.append(f"SKIPPED document on row {row_number}: invalid document_type '{document_type}'")
                elif visibility not in valid_visibility_values:
                    skipped += 1
                    notes.append(f"SKIPPED document on row {row_number}: invalid visibility '{visibility}'")
                else:
                    domain = [
                        ('product_tmpl_id', '=', product.id),
                        ('name', '=', document_name),
                    ]

                    if url:
                        domain.append(('url', '=', url))

                    document = ProductDocument.search(domain, limit=1)

                    document_vals = {
                        'product_tmpl_id': product.id,
                        'name': document_name,
                        'document_type': document_type,
                        'visibility': visibility,
                        'url': url,
                        'attachment_filename': attachment_filename,
                        'notes': document_notes,
                    }

                    if document:
                        updated += 1
                        if self.dry_run:
                            notes.append(f"DRY RUN row {row_number}: would update product document: {manufacturer_name} {mpn} / {document_name}")
                        else:
                            document.write(document_vals)
                            notes.append(f"UPDATED product document row {row_number}: {manufacturer_name} {mpn} / {document_name}")
                    else:
                        created += 1
                        if self.dry_run:
                            notes.append(f"DRY RUN row {row_number}: would create product document: {manufacturer_name} {mpn} / {document_name}")
                        else:
                            ProductDocument.create(document_vals)
                            notes.append(f"CREATED product document row {row_number}: {manufacturer_name} {mpn} / {document_name}")

            connector_type_name = self._clean(row.get('connector_type'))
            connector_direction = self._normalize_connector_direction(row.get('connector_direction') or row.get('direction'))

            if connector_type_name and connector_direction:
                quantity = self._parse_int(row.get('connector_quantity') or row.get('quantity'), default=1)
                connector_notes = self._clean(row.get('connector_notes') or row.get('notes'))

                if quantity <= 0:
                    quantity = 1

                if connector_direction not in valid_directions:
                    skipped += 1
                    notes.append(f"SKIPPED connector on row {row_number}: invalid connector direction '{connector_direction}'")
                else:
                    connector_type = ConnectorType.search([('name', '=', connector_type_name)], limit=1)

                    if not connector_type and self.dry_run:
                        notes.append(f"DRY RUN row {row_number}: would create connector type: {connector_type_name}")
                    elif not connector_type:
                        connector_type = ConnectorType.create({'name': connector_type_name})
                        notes.append(f"CREATED connector type: {connector_type_name}")

                    connector = False
                    if connector_type:
                        connector = self._find_existing_connector(
                            ProductConnector, product, connector_type, connector_direction, touched_connector_ids
                        )
                        if connector:
                            touched_connector_ids.add(connector.id)

                    connector_vals = {
                        'product_template_id': product.id,
                        'direction': connector_direction,
                        'quantity': quantity,
                        'notes': connector_notes,
                    }

                    if connector_type:
                        connector_vals['connector_type_id'] = connector_type.id

                    if connector:
                        updated += 1
                        if self.dry_run:
                            notes.append(f"DRY RUN row {row_number}: would update product connector: {manufacturer_name} {mpn} / {connector_type_name} / {connector_direction}")
                        else:
                            connector.write(connector_vals)
                            notes.append(f"UPDATED product connector row {row_number}: {manufacturer_name} {mpn} / {connector_type_name} / {connector_direction}")
                    else:
                        created += 1
                        if self.dry_run:
                            notes.append(f"DRY RUN row {row_number}: would create product connector: {manufacturer_name} {mpn} / {connector_type_name} / {connector_direction}")
                        else:
                            new_connector = ProductConnector.create(connector_vals)
                            touched_connector_ids.add(new_connector.id)
                            notes.append(f"CREATED product connector row {row_number}: {manufacturer_name} {mpn} / {connector_type_name} / {connector_direction}")

        return self._summary('Full Library', created, updated, skipped, notes)

