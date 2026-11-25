from odoo import models, fields


class AvEquipmentType(models.Model):
    _name = 'av.equipment.type'
    _description = 'AV Equipment Type'
    _rec_name = 'name'

    name = fields.Char(string='Equipment Type', required=True)

    category_id = fields.Many2one(
        'av.category',
        string='Category'
    )

    notes = fields.Text(string='Notes')
    active = fields.Boolean(string='Active', default=True)
