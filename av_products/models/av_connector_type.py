from odoo import models, fields


class AvConnectorType(models.Model):
    _name = 'av.connector.type'
    _description = 'AV Connector Type'
    _rec_name = 'name'

    name = fields.Char(
        string='Connector Name',
        required=True
    )

    description = fields.Text(
        string='Description'
    )
