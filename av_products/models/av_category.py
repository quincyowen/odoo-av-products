from odoo import models, fields


class AvCategory(models.Model):
    _name = 'av.category'
    _description = 'AV Category'
    _rec_name = 'name'

    name = fields.Char(string='Category Name', required=True)
    description = fields.Text(string='Description')
    active = fields.Boolean(string='Active', default=True)
