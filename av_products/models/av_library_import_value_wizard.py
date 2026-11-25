from odoo import api, fields, models, _
from odoo.exceptions import UserError


CONNECTOR_DIRECTION_SELECTION = [
    ('input', 'Input'),
    ('output', 'Output'),
    ('bidirectional', 'Bidirectional'),
    ('not_applicable', 'Not Applicable'),
]


class AvLibraryImportSessionFieldMap(models.Model):
    _inherit = 'av.library.import.session.field.map'

    def action_open_value_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Fix Imported Value'),
            'res_model': 'av.library.import.value.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_id': self.id,
                'default_map_line_id': self.id,
            },
        }


class AvLibraryImportValueWizard(models.TransientModel):
    _name = 'av.library.import.value.wizard'
    _description = 'AV Library Import Value Correction Wizard'

    map_line_id = fields.Many2one(
        'av.library.import.session.field.map',
        string='Import Review Row',
        required=True,
        readonly=True,
    )
    source_column = fields.Char(string='CSV Column', readonly=True)
    target_field = fields.Char(string='AV Library Field', readonly=True)
    original_value = fields.Char(string='Original CSV Value', readonly=True)
    current_value = fields.Char(string='Current Value', readonly=True)

    value_text = fields.Char(string='Value')
    connector_direction = fields.Selection(
        CONNECTOR_DIRECTION_SELECTION,
        string='Connector Direction',
    )
    use_connector_direction = fields.Boolean(
        string='Use Connector Direction Dropdown',
        compute='_compute_use_connector_direction',
    )

    @api.depends('source_column', 'target_field')
    def _compute_use_connector_direction(self):
        for wizard in self:
            source = (wizard.source_column or '').strip().lower()
            target = (wizard.target_field or '').strip().lower()
            wizard.use_connector_direction = (
                source == 'connector_direction'
                or target == 'connector_direction'
            )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)

        line_id = self.env.context.get('default_map_line_id') or self.env.context.get('active_id')
        if not line_id:
            return res

        line = self.env['av.library.import.session.field.map'].browse(line_id).exists()
        if not line:
            return res

        current = line.corrected_value or line.sample_value or ''
        source = line.source_column or ''
        target = line.target_field or ''
        use_direction = (
            source.strip().lower() == 'connector_direction'
            or target.strip().lower() == 'connector_direction'
        )

        res.update({
            'map_line_id': line.id,
            'source_column': source,
            'target_field': target,
            'original_value': line.sample_value or '',
            'current_value': current,
            'value_text': current,
        })

        if use_direction and current in dict(CONNECTOR_DIRECTION_SELECTION):
            res['connector_direction'] = current

        return res

    def action_apply(self):
        self.ensure_one()
        line = self.map_line_id.exists()
        if not line:
            raise UserError(_('The import review row no longer exists.'))

        source = (line.source_column or '').strip().lower()
        target = (line.target_field or '').strip().lower()
        use_direction = source == 'connector_direction' or target == 'connector_direction'

        if use_direction:
            if not self.connector_direction:
                raise UserError(_(
                    'Choose a valid connector direction: input, output, bidirectional, or not_applicable.'
                ))
            value = self.connector_direction
        else:
            value = self.value_text or ''

        line.write({'corrected_value': value})
        return {'type': 'ir.actions.act_window_close'}
