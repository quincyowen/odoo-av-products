from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AvLibraryImportIssue(models.Model):
    _name = 'av.library.import.issue'
    _description = 'AV Library Import Row-Level Validation Issue'
    _order = 'session_id, severity_sort, row_number, id'

    session_id = fields.Many2one(
        'av.library.import.session',
        string='Import Session',
        required=True,
        ondelete='cascade',
    )

    row_number = fields.Integer(string='CSV Row', readonly=True)
    record_key = fields.Char(string='Record / Product Key', readonly=True)

    source_column = fields.Char(string='CSV Column', readonly=True)
    target_field = fields.Char(string='AV Library Field', readonly=True)

    original_value = fields.Char(string='Original Value', readonly=True)
    corrected_value = fields.Char(string='Value to Use')

    severity = fields.Selection([
        ('red', 'Red - Must Fix'),
        ('yellow', 'Yellow - Review'),
        ('neutral', 'Neutral'),
        ('green', 'Green'),
    ], string='Severity', default='neutral', required=True)

    severity_sort = fields.Integer(string='Severity Sort', compute='_compute_severity_sort', store=True)

    message = fields.Char(string='Message', readonly=True)

    correction_type = fields.Selection([
        ('text', 'Text'),
        ('selection', 'Selection'),
        ('number', 'Number'),
        ('boolean', 'Boolean'),
        ('url', 'URL'),
    ], string='Correction Type', default='text')

    allowed_values = fields.Char(string='Allowed Values', readonly=True)

    fixed = fields.Boolean(string='Fixed?', compute='_compute_fixed', store=True)

    @api.depends('severity')
    def _compute_severity_sort(self):
        order = {
            'red': 10,
            'yellow': 20,
            'neutral': 30,
            'green': 40,
        }
        for issue in self:
            issue.severity_sort = order.get(issue.severity, 99)

    @api.depends('corrected_value', 'original_value')
    def _compute_fixed(self):
        for issue in self:
            issue.fixed = bool(issue.corrected_value and issue.corrected_value != issue.original_value)

class AvLibraryImportIssueValidation(models.Model):
    _inherit = 'av.library.import.issue'

    @api.constrains('corrected_value', 'source_column', 'target_field', 'correction_type')
    def _check_corrected_value_allowed(self):
        valid_connector_directions = {'input', 'output', 'bidirectional', 'not_applicable'}

        for issue in self:
            value = (issue.corrected_value or '').strip()
            if not value:
                continue

            source = (issue.source_column or '').strip().lower()
            target = (issue.target_field or '').strip().lower()
            is_connector_direction = (
                source == 'connector_direction'
                or target == 'connector_direction'
            )

            if is_connector_direction and value not in valid_connector_directions:
                raise ValidationError(
                    "Invalid connector direction correction: %s. "
                    "Use input, output, bidirectional, or not_applicable." % value
                )

