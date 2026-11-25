from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AvLibraryImportIssueAction(models.Model):
    _inherit = 'av.library.import.issue'

    def action_open_issue_value_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Fix Import Issue Value'),
            'res_model': 'av.library.import.issue.value.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_id': self.id,
                'default_issue_id': self.id,
            },
        }


class AvLibraryImportIssueValueWizard(models.TransientModel):
    _name = 'av.library.import.issue.value.wizard'
    _description = 'AV Library Import Issue Value Correction Wizard'

    issue_id = fields.Many2one('av.library.import.issue', string='Import Issue', required=True, readonly=True)

    row_number = fields.Integer(string='CSV Row', readonly=True)
    record_key = fields.Char(string='Record / Product Key', readonly=True)
    source_column = fields.Char(string='CSV Column', readonly=True)
    target_field = fields.Char(string='AV Library Field', readonly=True)
    original_value = fields.Char(string='Bad / Original Value', readonly=True)
    current_value = fields.Char(string='Current Value to Use', readonly=True)
    message = fields.Char(string='Problem', readonly=True)
    allowed_values = fields.Char(string='Allowed Values', readonly=True)

    value_text = fields.Char(string='Value to Use')
    connector_direction = fields.Selection([
        ('input', 'Input'),
        ('output', 'Output'),
        ('bidirectional', 'Bidirectional'),
        ('not_applicable', 'Not Applicable'),
    ], string='Connector Direction')

    use_connector_direction = fields.Boolean(compute='_compute_use_connector_direction')

    @api.depends('source_column', 'target_field')
    def _compute_use_connector_direction(self):
        for wizard in self:
            source = (wizard.source_column or '').strip().lower()
            target = (wizard.target_field or '').strip().lower()
            wizard.use_connector_direction = source == 'connector_direction' or target == 'connector_direction'

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        issue_id = self.env.context.get('default_issue_id') or self.env.context.get('active_id')
        if not issue_id:
            return res

        issue = self.env['av.library.import.issue'].browse(issue_id).exists()
        if not issue:
            return res

        current = issue.corrected_value or ''
        res.update({
            'issue_id': issue.id,
            'row_number': issue.row_number,
            'record_key': issue.record_key or '',
            'source_column': issue.source_column or '',
            'target_field': issue.target_field or '',
            'original_value': issue.original_value or '',
            'current_value': current,
            'message': issue.message or '',
            'allowed_values': issue.allowed_values or '',
            'value_text': current,
        })

        if current in ['input', 'output', 'bidirectional', 'not_applicable']:
            res['connector_direction'] = current

        return res

    def action_apply(self):
        self.ensure_one()
        issue = self.issue_id.exists()
        if not issue:
            raise UserError(_('The import issue no longer exists.'))

        source = (issue.source_column or '').strip().lower()
        target = (issue.target_field or '').strip().lower()
        use_direction = source == 'connector_direction' or target == 'connector_direction'

        if use_direction:
            if not self.connector_direction:
                raise UserError(_('Choose a valid connector direction.'))
            value = self.connector_direction
        else:
            value = self.value_text or ''

        issue.write({'corrected_value': value})
        return {'type': 'ir.actions.act_window_close'}
