// Mirrors backend/openapi.yaml's AIReportPublic schema exactly (FD-058).
// `summary` holds the four FACTUAL narrative sections plus
// missing_data; `recommendations` is its own top-level field - the
// same split the backend model keeps as two separate JSONB columns
// (FR-042: "clearly separate facts from AI-generated
// recommendations") so this type alone is enough to render the two
// differently without re-parsing anything.
//
// Finance (spec Section 35 #9: Owner/Accountant only). For a viewer
// without financial-report access the backend sends
// `finance_redacted: true`, nulls `financial_overview` and empties the
// two `financial_*` lists. On older reports written before finance was
// generated separately it also sends `narrative_withheld: true` and
// nulls every narrative section. Newer reports carry
// `financial_recommendations`/`financial_missing_data`; older ones may
// not, hence optional.
export interface AIReportSummary {
  business_overview: string | null;
  employee_productivity: string | null;
  financial_overview: string | null;
  operational_problems: string | null;
  missing_data: string[];
  financial_recommendations?: string[];
  financial_missing_data?: string[];
}

export interface AIReportPublic {
  id: string;
  organization_id: string;
  report_type: string;
  period_start: string;
  period_end: string;
  // Not rendered anywhere in FD-060 - the raw FD-056 snapshot, kept
  // for later auditability, not meant for direct display.
  metrics_snapshot: Record<string, unknown>;
  summary: AIReportSummary;
  recommendations: string[];
  model: string;
  provider: string;
  generated_at: string;
  created_at: string;
  finance_redacted: boolean;
  narrative_withheld: boolean;
}
