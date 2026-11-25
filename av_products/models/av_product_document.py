from odoo import models, fields

class AvProductDocument(models.Model):
    _name = 'av.product.document'
    _description = 'AV Product Document'
    _order = 'name'

    name = fields.Char(required=True)

    product_tmpl_id = fields.Many2one(
        'product.template',
        string='Product',
        required=True,
        ondelete='cascade'
    )

    document_type = fields.Selection([
        ('datasheet', 'Datasheet'),
        ('manual', 'Manual'),
        ('firmware', 'Firmware'),
        ('cad', 'CAD Drawing'),
        ('image', 'Image'),
        ('marketing', 'Marketing'),
        ('other', 'Other')
    ], required=True, default='datasheet')

    visibility = fields.Selection([
        ('internal', 'Internal Only'),
        ('vendor', 'Vendor Restricted'),
        ('client', 'Client Visible')
    ], required=True, default='internal')

    attachment = fields.Binary(string='File')
    attachment_filename = fields.Char(string='Filename')

    url = fields.Char(string='External URL')

    notes = fields.Text()
