import csv

csv_path = '/mnt/extra-addons/av_products/data/product_import_templates/av_product_documents_import_template.csv'

Product = env['product.template']
Manufacturer = env['av.manufacturer']
ProductDocument = env['av.product.document']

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


def clean(value):
    return (value or '').strip()


with open(csv_path, newline='', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)

    created = 0
    updated = 0
    skipped = 0

    for row_number, row in enumerate(reader, start=2):
        manufacturer_name = clean(row.get('manufacturer'))
        mpn = clean(row.get('mpn'))
        document_name = clean(row.get('document_name'))
        document_type = clean(row.get('document_type') or 'datasheet').lower()
        visibility = clean(row.get('visibility') or 'internal').lower()
        url = clean(row.get('url'))
        attachment_filename = clean(row.get('attachment_filename'))
        notes = clean(row.get('notes'))

        if not manufacturer_name or not mpn or not document_name:
            skipped += 1
            print(f"SKIPPED row {row_number}: missing manufacturer, mpn, or document_name: {row}")
            continue

        if document_type not in valid_document_types:
            skipped += 1
            print(f"SKIPPED row {row_number}: invalid document_type '{document_type}' for {manufacturer_name} {mpn} / {document_name}")
            continue

        if visibility not in valid_visibility_values:
            skipped += 1
            print(f"SKIPPED row {row_number}: invalid visibility '{visibility}' for {manufacturer_name} {mpn} / {document_name}")
            continue

        manufacturer = Manufacturer.search([
            ('name', '=', manufacturer_name)
        ], limit=1)

        if not manufacturer:
            skipped += 1
            print(f"SKIPPED row {row_number}: manufacturer not found: {manufacturer_name}")
            continue

        product = Product.search([
            ('av_manufacturer_id', '=', manufacturer.id),
            ('av_mpn', '=', mpn),
        ], limit=1)

        if not product:
            skipped += 1
            print(f"SKIPPED row {row_number}: product not found: {manufacturer_name} {mpn}")
            continue

        vals = {
            'product_tmpl_id': product.id,
            'name': document_name,
            'document_type': document_type,
            'visibility': visibility,
            'url': url,
            'attachment_filename': attachment_filename,
            'notes': notes,
        }

        existing_domain = [
            ('product_tmpl_id', '=', product.id),
            ('name', '=', document_name),
        ]

        if url:
            existing_domain.append(('url', '=', url))

        existing = ProductDocument.search(existing_domain, limit=1)

        if existing:
            existing.write(vals)
            updated += 1
            print(f"UPDATED document: {manufacturer_name} {mpn} / {document_name}")
        else:
            ProductDocument.create(vals)
            created += 1
            print(f"CREATED document: {manufacturer_name} {mpn} / {document_name}")

print("Product document import complete")
print(f"Created: {created}")
print(f"Updated: {updated}")
print(f"Skipped: {skipped}")

env.cr.commit()
