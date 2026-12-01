export type ProcessingStatus = 'queued' | 'processing' | 'completed' | 'partial_success' | 'failed'
export type ProcessingStage = 'document_processing' | 'ai_extraction' | 'financial_validation'
export type ValidationStatus = 'valid' | 'requires_review' | 'not_validated'
export type ExtractionStatus = 'success' | 'partial_success' | 'failed'
export type DecimalString = string

export interface HealthResponse { status: 'ok' }
export interface ApiErrorResponse { error: { code: string; message: string } }
export interface UploadedDocument { document_id: string; filename: string; status: ProcessingStatus }
export interface UploadResponse { batch_id: string; job_id: string; total_documents: number; documents: UploadedDocument[] }
export interface DocumentSearchParams { q?: string; file_type?: string; status?: ProcessingStatus; validation_status?: ValidationStatus; batch_id?: string; limit?: number; offset?: number; mode?: 'keyword' | 'semantic'; deduplicate?: string }
export interface DocumentSummary {
  document_id: string; batch_id: string; filename: string; file_type: string | null; file_size: number
  status: ProcessingStatus; validation_status: ValidationStatus | null; invoice_count: number
  validation_issue_count: number; attempt: number; created_at: string; updated_at: string
}
export interface DocumentSearchResponse { total: number; limit: number; offset: number; documents: DocumentSummary[] }
export interface DocumentStatusResponse {
  document_id: string; batch_id: string; filename: string; file_type: string | null; status: ProcessingStatus
  stage: ProcessingStage | null; attempt: number; validation_status: ValidationStatus | null
  created_at: string; started_at: string | null; updated_at: string; completed_at: string | null
  error: { code: string; message: string } | null
}
export interface SourceReference { page_numbers: number[]; sheet_name: string | null; row_start: number | null; row_end: number | null }
export interface ExtractionIssue { field_name: string; issue_type: 'missing' | 'ambiguous' | 'unreadable' | 'conflicting'; message: string; raw_value: string | null; sources: SourceReference[] }
export interface InvoiceLineItem { description: string | null; quantity: DecimalString | null; unit_price: DecimalString | null; amount: DecimalString | null; sources: SourceReference[]; issues: ExtractionIssue[] }
export interface ExtractedInvoice {
  invoice_number: string | null; invoice_date: string | null; supplier_name: string | null; customer_name: string | null
  subtotal: DecimalString | null; tax: DecimalString | null; total: DecimalString | null; currency: string | null
  line_items: InvoiceLineItem[]; sources: SourceReference[]; issues: ExtractionIssue[]
}
export interface ExtractionMetrics { processing_time_seconds: number | null; api_requests: number; successful_requests: number; failed_requests: number; input_tokens: number | null; output_tokens: number | null; total_tokens: number | null }
export interface ProcessingError { error_code: string; stage: string; message: string; page_number: number | null; sheet_name: string | null; row_number: number | null; column_name: string | null; recoverable: boolean }
export interface ExtractionResult { schema_version: '1.0'; document_id: string; filename: string; file_type: string | null; status: ExtractionStatus; invoices: ExtractedInvoice[]; metrics: ExtractionMetrics; warnings: string[]; errors: ProcessingError[] }
export type ValidationIssueCode = 'MISSING_FIELD' | 'UNCERTAIN_FIELD' | 'INVALID_NUMERIC_VALUE' | 'NEGATIVE_VALUE' | 'LINE_ITEM_MISMATCH' | 'SUBTOTAL_MISMATCH' | 'TOTAL_MISMATCH' | 'CALCULATION_UNVERIFIABLE' | 'DUPLICATE_INVOICE' | 'CROSS_DOCUMENT_MISMATCH' | 'EXTRACTION_INCOMPLETE'
export interface ValidationIssue { code: ValidationIssueCode; field: string; message: string; expected_value: string | null; actual_value: string | null; difference: DecimalString | null; line_item_index: number | null; sources: SourceReference[] }
export interface InvoiceValidationResult { invoice_index: number; invoice: ExtractedInvoice; issues: ValidationIssue[]; status: ValidationStatus; requires_manual_review: boolean; issue_count: number }
export interface ValidationResult { document_id: string; filename: string; file_type: string | null; extraction_status: ExtractionStatus; invoices: InvoiceValidationResult[]; issues: ValidationIssue[]; metrics: ExtractionMetrics; warnings: string[]; errors: ProcessingError[]; invoice_count: number; status: ValidationStatus; requires_manual_review: boolean; issue_count: number }
export interface CorrectionRecord { revision: number; changed_at: string; changes: Record<string, unknown>; invoice_index: number | null; line_item_indexes: number[]; reason: string | null }
export interface InvoiceApprovalRecord { invoice_index: number; revision: number; reviewed_revision: number; approved: boolean; changed_at: string; reason: string }
export interface DocumentResultsResponse { document_id: string; batch_id: string; filename: string; status: ProcessingStatus; validation_status: ValidationStatus | null; revision: number; original_extraction: ExtractionResult | null; extraction: ExtractionResult | null; validation: ValidationResult | null; corrections: CorrectionRecord[]; approvals?: InvoiceApprovalRecord[] }
export interface InvoiceCorrectionFields { invoice_number?: string | null; invoice_date?: string | null; supplier_name?: string | null; customer_name?: string | null; subtotal?: DecimalString | null; tax?: DecimalString | null; total?: DecimalString | null; currency?: string | null }
export interface LineItemCorrectionFields { description?: string | null; quantity?: DecimalString | null; unit_price?: DecimalString | null; amount?: DecimalString | null }
export interface CorrectionRequest { revision: number; invoice_index: number; fields?: InvoiceCorrectionFields; line_item_updates?: { line_item_index: number; fields: LineItemCorrectionFields }[]; reason: string; approve?: boolean }
export interface CorrectionResponse { document_id: string; revision: number; status: ProcessingStatus; validation_status: ValidationStatus | null; correction_count: number; validation_issue_count: number; affected_document_ids: string[] }
export interface ReprocessResponse { document_id: string; batch_id: string; job_id: string; status: ProcessingStatus; attempt: number }
