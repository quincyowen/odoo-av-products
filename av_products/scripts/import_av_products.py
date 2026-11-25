import csv
from odoo import fields

csv_path = '/mnt/extra-addons/av_products/data/product_import_templates/av_product_import_template.csv'

Product = env['product.template']
Manufacturer = env['av.manufacturer']
EquipmentType = env['av.equipment.type']


def clean(value):
    return (value or '').strip()


def parse_float(value, default=0.0):
    value = clean(value)
    if not value:
        return default
    value = value.replace('$', '').replace(',', '')
    try:
        return float(value)
    except ValueError:
        return default


def parse_bool(value):
    value = clean(value).lower()
    return value in {'true', 'yes', 'y', '1', 'x'}


with open(csv_path, newline='', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)

    created = 0
    updated = 0
    skipped = 0

    for row_number, row in enumerate(reader, start=2):
        manufacturer_name = clean(row.get('manufacturer'))
        mpn = clean(row.get('mpn'))
        product_name = clean(row.get('product_name'))

        if not manufacturer_name or not mpn or not product_name:
            skipped += 1
            print(f"SKIPPED row {row_number}: missing manufacturer, mpn, or product_name: {row}")
            continue

        manufacturer = Manufacturer.search([
            ('name', '=', manufacturer_name)
        ], limit=1)

        if not manufacturer:
            manufacturer = Manufacturer.create({
                'name': manufacturer_name
            })
            print(f"CREATED manufacturer: {manufacturer_name}")

        equipment_type_name = clean(row.get('equipment_type'))
        equipment_type = False

        if equipment_type_name:
            equipment_type = EquipmentType.search([
                ('name', '=', equipment_type_name)
            ], limit=1)

            if not equipment_type:
                equipment_type = EquipmentType.create({
                    'name': equipment_type_name
                })
                print(f"CREATED equipment type: {equipment_type_name}")

        product = Product.search([
            ('av_manufacturer_id', '=', manufacturer.id),
            ('av_mpn', '=', mpn),
        ], limit=1)

        vals = {
            'name': product_name,
            'av_manufacturer_id': manufacturer.id,
            'av_mpn': mpn,
            'av_equipment_type_id': equipment_type.id if equipment_type else False,
            'av_customer_descriptor': clean(row.get('customer_descriptor')),
            'av_short_description': clean(row.get('short_description')),
            'av_datasheet_url': clean(row.get('datasheet_url')),
            'av_width_in': parse_float(row.get('width_in')),
            'av_height_in': parse_float(row.get('height_in')),
            'av_depth_in': parse_float(row.get('depth_in')),
            'av_weight_lb': parse_float(row.get('weight_lb')),
            'av_power_draw_watts': parse_float(row.get('power_draw_watts')),
            'av_networked': parse_bool(row.get('networked')),
            'av_dante_enabled': parse_bool(row.get('dante_enabled')),
            'av_ndi_enabled': parse_bool(row.get('ndi_enabled')),
            'av_rack_units': parse_float(row.get('rack_units')),
            'av_last_imported': fields.Datetime.now(),
            'sale_ok': True,
            'purchase_ok': True,
        }

        if product:
            product.write(vals)
            updated += 1
            print(f"UPDATED product: {manufacturer_name} {mpn}")
        else:
            Product.create(vals)
            created += 1
            print(f"CREATED product: {manufacturer_name} {mpn}")

print("Product import complete")
print(f"Created: {created}")
print(f"Updated: {updated}")
print(f"Skipped: {skipped}")

env.cr.commit()
