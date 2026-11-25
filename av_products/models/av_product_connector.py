from odoo import models, fields


class AvProductConnector(models.Model):
    _name = 'av.product.connector'
    _description = 'AV Product Connector'
    _rec_name = 'connector_type_id'

    product_template_id = fields.Many2one(
        'product.template',
        string='Product',
        required=True,
        ondelete='cascade'
    )

    direction = fields.Selection([
        ('input', 'Input'),
        ('output', 'Output'),
        ('bidirectional', 'Bidirectional'),
        ('not_applicable', 'Not Applicable / Unspecified'),
        
        ('control', 'Control'),
        ('power', 'Power'),
        ('other', 'Other'),
    ], string='Direction', required=True)

    connector_type_id = fields.Many2one(
        'av.connector.type',
        string='Connector Type',
        required=True
    )

    quantity = fields.Integer(
        string='Quantity',
        default=1
    )

    notes = fields.Char(
        string='Notes'
    )
