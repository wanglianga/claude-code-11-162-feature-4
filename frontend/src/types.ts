// 金额一律为整数分（*_cents）；展示用 yuan 字符串由 format.ts 处理。
export type Role = 'employee' | 'manager' | 'finance' | 'cashier' | 'admin'

export interface UserBrief {
  id: number
  username: string
  name: string
  role: Role
  department: string
  manager_id: number | null
}

export interface ApiErrorBody {
  error: { code: string; message: string; details?: any }
}

export interface Receipt {
  id: number
  receipt_no: string
  issuer: string
  kind: string
  title: string
  total_cents: number
  total_yuan?: string
  service_start: string | null
  service_end: string | null
  period_evidence: string
  file_name: string
  file_aliases: string[]
  content_sha256: string
  sample: any
  registered_by: number
  registered_by_name?: string
  occupancy?: Occupancy | null
}

export interface Occupancy {
  line_id: number
  line_status: string
  report_id: number
  report_code: string
  report_status: string
  employee_id: number
  employee_name: string
}

export interface ExpenseLine {
  id: number
  report_id: number
  seq: number
  receipt_id: number
  category: string
  description: string
  payer_type: 'self' | 'company' | 'third_party'
  payer_name: string
  paid_cents: number
  business_cents: number
  private_cents: number
  recognized_cents: number | null
  status: 'draft' | 'submitted' | 'approved' | 'returned' | 'rejected' | 'denied' | 'cancelled'
  verify_note: string
  verified_by_name?: string
  verified_at?: string | null
  supplement_request: string
  supplement_evidence: string
  supplement_file: string
  returned_at?: string | null
  return_count: number
  denied_reason: string
  denied_at?: string | null
  service_start?: string | null
  service_end?: string | null
  period_basis: string
  receipt?: Receipt
}

export interface Trip {
  id: number
  code: string
  employee_id: number
  purpose: string
  destinations: string[]
  start_date: string
  end_date: string
  status: 'draft' | 'submitted' | 'approved' | 'rejected' | 'cancelled' | 'completed'
  scope_note: string
  approved_scope: Record<string, any>
  submitted_manager_id: number | null
  submitted_at?: string
  approved_by_name?: string | null
  approved_at?: string | null
  approve_note: string
  reject_reason: string
  employee?: UserBrief
}

export interface PaymentOrder {
  id: number
  code: string
  direction: 'out' | 'in'
  kind: 'loan_disbursement' | 'net_settlement' | 'repayment' | 'recovery_repayment' | 'ticket_topup'
  employee_id: number
  employee_name?: string
  amount_cents: number
  amount_yuan?: string
  status: 'pending' | 'succeeded' | 'failed' | 'unknown'
  account_label: string
  receipt_ref: string
  sim_script: string
  sim_step: number
  query_count: number
  gateway_ref: string
  fail_reason: string
  loan_id?: number | null
  report_id?: number | null
  settlement_id?: number | null
  adjustment_id?: number | null
  ticket_change_id?: number | null
  created_by_name?: string
  executed_by_name?: string
  executed_at?: string | null
  settled_at?: string | null
  created_at: string
}

export interface Loan {
  id: number
  code: string
  trip_id: number
  employee_id: number
  requested_cents: number
  approved_cents: number | null
  status: 'submitted' | 'approved' | 'disbursed' | 'settled' | 'closed' | 'rejected' | 'cancelled'
  reason: string
  submitted_at: string
  approved_by_name?: string | null
  approved_at?: string | null
  approve_note: string
  reject_reason: string
  employee?: UserBrief
  trip_code?: string
  payments: PaymentOrder[]
  disbursed_cents: number
  repaid_cents: number
  offset_cents: number
  outstanding_cents: number
}

export interface Settlement {
  id: number
  code: string
  report_id: number
  loan_id: number
  recognized_total_cents: number
  loan_balance_cents: number
  offset_cents: number
  net_payable_cents: number
  repayment_due_cents: number
  status: 'open' | 'awaiting_payment' | 'awaiting_repayment' | 'completed'
  created_at: string
  completed_at?: string | null
}

export interface Adjustment {
  id: number
  code: string
  report_id: number
  line_id?: number | null
  employee_id: number
  amount_cents: number
  repaid_cents: number
  outstanding_cents: number
  status: 'open' | 'partially_repaid' | 'repaid'
  reason: string
  evidence: string
  created_by_name?: string
  created_at: string
  resolved_at?: string | null
}

export interface Closure {
  can_close: boolean
  blockers: { code: string; message: string; count?: number }[]
}

export interface Report {
  id: number
  code: string
  employee_id: number
  trip_id: number
  title: string
  status: 'draft' | 'submitted' | 'needs_supplement' | 'verified' | 'settling' | 'settled' | 'closed' | 'cancelled'
  created_at: string
  updated_at: string
  submitted_at?: string | null
  closed_at?: string | null
  reopen_count: number
  employee?: UserBrief
  trip?: Trip
  lines: ExpenseLine[]
  totals: {
    line_count: number
    paid_total: number
    business_total: number
    private_total: number
    recognized_total: number
    open_lines: number
    returned_lines: number
    approved_lines: number
    rejected_lines: number
    denied_lines: number
  }
  settlement?: Settlement | null
  adjustments: Adjustment[]
  payments: PaymentOrder[]
  closure: Closure
}

export interface LedgerEntry {
  id: number
  event_key: string
  occurred_at: string
  account: string
  account_name?: string
  direction: 'debit' | 'credit'
  amount_cents: number
  ref_type: string
  ref_id?: number | null
  memo: string
}

export interface Scenario {
  key: string
  title: string
  desc: string
  icon: string
}

export interface DemoStep {
  title: string
  detail: string
  tone: 'info' | 'success' | 'warn' | 'blocked' | 'error'
}

export interface DemoResult {
  key: string
  title: string
  ok: boolean
  blocked?: boolean
  steps: DemoStep[]
  summary: string
}

// ---------------------------------------------------------------- 票证退改签

export type TicketChangeStatus =
  | 'submitted' | 'manager_rejected' | 'manager_approved' | 'finance_verified' | 'executing'
  | 'op_rejected' | 'atomic_done' | 'new_issued' | 'refund_tracking' | 'dual_tickets'
  | 'dual_kept' | 'funds_pending' | 'funds_settled' | 'completed' | 'cancelled'

export interface TicketSegment {
  id: number
  ticket_id: number
  seq: number
  service_date: string
  from_station: string
  to_station: string
  carrier_no: string
  price_cents: number
  price_yuan?: string
  scope_hint: 'business' | 'private'
  status: 'available' | 'used' | 'refunded' | 'changed'
  used_at?: string | null
}

export interface Ticket {
  id: number
  ticket_no: string
  provider: string
  kind: 'train' | 'flight' | 'bus' | 'other'
  title: string
  passenger_name: string
  passenger_id_no: string
  employee_id: number | null
  status: 'valid' | 'partial_used' | 'used' | 'changed_superseded' | 'refunded'
    | 'partially_refunded' | 'void'
  face_total_cents: number
  face_total_yuan?: string
  paid_cents: number
  paid_yuan?: string
  payer_card_label: string
  purchase_ref: string
  purchased_at?: string | null
  remark: string
  segments: TicketSegment[]
  employee?: UserBrief
  latest_change?: { id: number; code: string; status: string; protocol: string | null } | null
  active_change?: { id: number; code: string; status: string } | null
}

export interface QuoteSegment {
  seq: number
  replace_segment_id?: number | null
  service_date: string
  from_station: string
  to_station: string
  carrier_no?: string
  scope: 'business' | 'private'
  standard_cents?: number
  promo_cents?: number
  price_cents?: number
  price_source?: string
}

export interface TicketQuote {
  id: number
  quote_no: string
  ticket_id: number
  target_segments: QuoteSegment[]
  operated_segment_ids: number[]
  old_base_cents: number
  old_base_yuan?: string
  refund_fee_cents: number
  refund_fee_yuan?: string
  refund_net_cents: number
  refund_net_yuan?: string
  business_standard_cents: number
  business_standard_yuan?: string
  business_promo_cents: number
  business_promo_yuan?: string
  private_cents: number
  private_yuan?: string
  atomic_change_fee_cents: number
  atomic_change_fee_yuan?: string
  atomic_topup_cents: number
  atomic_topup_yuan?: string
  buy_advance_cents: number
  buy_advance_yuan?: string
  buy_net_add_cents: number
  buy_net_add_yuan?: string
  expires_at: string
  status: 'active' | 'used' | 'expired'
  valid_now?: boolean
}

export interface TicketOp {
  id: number
  op_no: string
  op_type: 'quote' | 'issue' | 'atomic_change' | 'refund' | 'query'
  change_id?: number | null
  ticket_id?: number | null
  new_ticket_id?: number | null
  refund_id?: number | null
  status: 'pending' | 'succeeded' | 'rejected' | 'unknown' | 'failed'
  sim_script: string
  sim_step: number
  query_count: number
  amount_cents: number
  amount_yuan?: string
  fee_cents: number
  fee_yuan?: string
  receipt_ref: string
  gateway_ref: string
  fail_reason: string
  applied_at?: string | null
  created_at: string
  request?: any
  result?: any
}

export interface TicketRefund {
  id: number
  refund_no: string
  change_id: number
  ticket_id: number
  segment_ids: number[]
  gross_cents: number
  gross_yuan?: string
  fee_cents: number
  fee_yuan?: string
  net_cents: number
  net_yuan?: string
  confirmed_cents: number
  confirmed_yuan?: string
  target_account: string
  status: 'pending' | 'succeeded' | 'unknown' | 'rejected' | 'failed'
  sim_script: string
  sim_step: number
  query_count: number
  op_id?: number | null
  receipt_ref: string
  gateway_ref: string
  fail_reason: string
  attempt: number
  created_at: string
  confirmed_at?: string | null
  op?: TicketOp | null
}

export interface TicketTodo {
  id: number
  change_id: number
  kind: string
  title: string
  detail: string
  assignee_role: string
  assignee_id?: number | null
  assignee_name?: string
  status: 'open' | 'done' | 'cancelled'
  anchor_ref: string
  created_at: string
  resolved_at?: string | null
  resolved_by_name?: string | null
  resolve_note: string
}

export interface ClosureBlocker {
  code: string
  message: string
  todo_id?: number
  kind?: string
}

export interface TicketChange {
  id: number
  code: string
  employee_id: number
  old_ticket_id: number
  original_report_id?: number | null
  original_line_id?: number | null
  change_trip_id?: number | null
  change_report_id?: number | null
  quote_id?: number | null
  status: TicketChangeStatus
  status_label?: string
  protocol?: 'atomic_swap' | 'buy_refund' | null
  exec_stage?: string
  reason: string
  passenger_name: string
  operated_segment_ids: number[]
  manager_scope: Record<string, any>
  target?: QuoteSegment[] | any[]
  max_additional_cents?: number | null
  max_additional_yuan?: string | null
  manager_note: string
  approver_name?: string | null
  approved_at?: string | null
  rejecter_name?: string | null
  reject_reason: string
  finance_note: string
  finance_check: Record<string, any>
  verifier_name?: string | null
  verified_at?: string | null
  old_base_cents: number
  old_base_yuan?: string
  expected_refund_cents: number
  expected_refund_yuan?: string
  confirmed_refund_cents: number
  confirmed_refund_yuan?: string
  net_additional_cents: number
  net_additional_yuan?: string
  private_bear_cents: number
  private_bear_yuan?: string
  employee_advance_cents: number
  employee_advance_yuan?: string
  created_at: string
  updated_at: string
  closed_at?: string | null
  employee?: UserBrief
  old_ticket?: Ticket | null
  new_ticket?: Ticket | null
  quote?: TicketQuote | null
  ops: TicketOp[]
  refunds: TicketRefund[]
  todos: TicketTodo[]
  original_report?: { id: number; code: string; status: string; title: string } | null
  change_report?: { id: number; code: string; status: string; title: string } | null
  original_line?: { id: number; seq: number; status: string; recognized_cents: number; paid_cents: number; description: string; report_code: string } | null
  topup_payment?: PaymentOrder | null
  closure: { can_close: boolean; blockers: ClosureBlocker[] }
}

export interface TicketQueue {
  changes: TicketChange[]
  my_changes: TicketChange[]
  manager_queue: TicketChange[]
  finance_queue: TicketChange[]
  cashier_topups: PaymentOrder[]
  open_todos: any[]
  counts: {
    total: number
    submitted: number
    manager_approved: number
    attention: number
    funds_pending: number
    completed: number
    open_todos: number
  }
}
