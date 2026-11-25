from odoo import models, fields


class AvManufacturer(models.Model):
    _name = 'av.manufacturer'
    _description = 'AV Manufacturer'
    _rec_name = 'name'

    name = fields.Char(
        string='Manufacturer Name',
        required=True
    )

    website = fields.Char(
        string='Website'
    )

    notes = fields.Text(
        string='Notes'
    )
