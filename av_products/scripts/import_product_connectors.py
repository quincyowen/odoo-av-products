import csv

csv_path = '/mnt/extra-addons/av_products/data/product_import_templates/av_product_connectors_import_template.csv'

Product = env['product.template']
Manufacturer = env['av.manufacturer']
ConnectorType = env['av.connector.type']
ProductConnector = env['av.product.connector']

# Must match the values accepted by av.product.connector / the import wizard.
# 'network' is a signal type, not a direction; put it in notes instead.
valid_directions = {
    'input',
    'output',
    'bidirectional',
    'not_applicable',
}


def clean(value):
    return (value or '').strip()


def parse_int(value, default=1):
    value = clean(value)
    if not value:
        return default
    try:
        parsed = int(float(value))
        return parsed if parsed > 0 else default
    except ValueError:
        return default


with open(csv_path, newline='', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)

    created = 0
    updated = 0
    skipped = 0

    for row_number, row in enumerate(reader, start=2):
        manufacturer_name = clean(row.get('manufacturer'))
        mpn = clean(row.get('mpn'))
        connector_type_name = clean(row.get('connector_type'))
        direction = clean(row.get('direction')).lower()
        quantity = parse_int(row.get('quantity'))
        notes = clean(row.get('notes'))

        if not manufacturer_name or not mpn or not connector_type_name or not direction:
            skipped += 1
            print(f"SKIPPED row {row_number}: missing manufacturer, mpn, connector_type, or direction: {row}")
            continue

        if direction not in valid_directions:
            skipped += 1
            print(f"SKIPPED row {row_number}: invalid direction '{direction}' for {manufacturer_name} {mpn} / {connector_type_name}")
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

        connector_type = ConnectorType.search([
            ('name', '=', connector_type_name)
        ], limit=1)

        if not connector_type:
            connector_type = ConnectorType.create({
                'name': connector_type_name
            })
            print(f"CREATED connector type: {connector_type_name}")

        vals = {
            'product_template_id': product.id,
            'connector_type_id': connector_type.id,
            'direction': direction,
            'quantity': quantity,
            'notes': notes,
        }

        existing = ProductConnector.search([
            ('product_template_id', '=', product.id),
            ('connector_type_id', '=', connector_type.id),
            ('direction', '=', direction),
            ('notes', '=', notes),
        ], limit=1)

        if existing:
            existing.write(vals)
            updated += 1
            print(f"UPDATED connector: {manufacturer_name} {mpn} / {connector_type_name} / {direction}")
        else:
            ProductConnector.create(vals)
            created += 1
            print(f"CREATED connector: {manufacturer_name} {mpn} / {connector_type_name} / {direction}")

print("Product connector import complete")
print(f"Created: {created}")
print(f"Updated: {updated}")
print(f"Skipped: {skipped}")

env.cr.commit()
