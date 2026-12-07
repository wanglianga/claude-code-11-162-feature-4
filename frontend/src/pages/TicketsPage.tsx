import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../auth'
import { api, fmtMoney, fmtDateTime, yuanToCents, PAYMENT_KIND_LABEL, TICKET_OP_TYPE_LABEL, TODO_KIND_LABEL } from '../api'
import { Btn, Card, ErrorBox, Field, Input, Modal, Notice, Pill, Select, Tabs, Textarea, useToast, Loading, Empty } from '../components/ui'
import { useApi } from '../hooks'
import type { TicketQueue, TicketChange, Ticket, TicketQuote, PaymentOrder, TicketRefund } from '../types'

const SCRIPT_OPTIONS = [
  { value: 'normal', label: '正常成功' },
  { value: 'unknown_then_ok', label: '超时未知（查询后成功）' },
  { value: 'unknown_always', label: '始终未知' },
  { value: 'reject', label: '票务端明确拒绝' },
  { value: 'fail', label: '操作失败' },
]

export default function TicketsPage() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const queue = useApi(() => api.get<TicketQueue>('/api/tickets/queue'), [])
  const [detailId, setDetailId] = useState<number | null>(null)
  const [wizard, setWizard] = useState(false)
  const [tab, setTab] = useState('work')

  const role = user!.role
  const isFinance = role === 'finance' || role === 'admin'
  const isCashier = role === 'cashier' || role === 'admin'
  const isManager = role === 'manager' || role === 'admin'

  const counts = queue.data?.counts

  if (detailId !== null) {
    return <TicketDetail id={detailId} onBack={() => setDetailId(null)} onChanged={() => queue.reload()} />
  }

  const changes = queue.data?.changes ?? []
  const myChanges = queue.data?.my_changes ?? []
  const managerQueue = queue.data?.manager_queue ?? []
  const financeQueue = queue.data?.finance_queue ?? []
  const topups = queue.data?.cashier_topups ?? []

  const tabs = [
    { key: 'work', label: role === 'employee' ? '我的改程' : role === 'manager' ? '待我批准' : role === 'cashier' ? '出纳差额' : '财务工作台',
      count: role === 'employee' ? myChanges.length : role === 'manager' ? managerQueue.length : role === 'cashier' ? topups.filter((p) => p.status !== 'succeeded').length : financeQueue.length },
    { key: 'all', label: '全部改程单', count: changes.length },
    ...(isCashier ? [{ key: 'cashier', label: '出纳差额队列', count: topups.length }] : []),
    { key: 'tickets', label: '票务端票证库' },
  ]

  const list: TicketChange[] = tab === 'all' ? changes
    : tab === 'work' ? (role === 'employee' ? myChanges : role === 'manager' ? managerQueue : role === 'cashier' ? changes.filter((c) => c.topup_payment && c.topup_payment.status !== 'succeeded') : financeQueue)
    : changes

  return (
    <div>
      <div className="doc-banner">
        <div style={{ fontSize: 34 }}>🎫</div>
        <div className="grow">
          <h2>差旅票证退改签 · 本地虚构票务端 HJ-TICKET</h2>
          <p>稳定票号 / 自然人旅客 / 服务日期路线 / 可用区段 / 有效状态；模拟报价、出票、原子换票、退票与按原操作查结果，不连接真实航空铁路。
            公司标准协议为<b>原子换票</b>（补净差额+变更费、无两张有效票）；票务端同时提供<b>先买后退</b>（促销更省但需垫全额、有退款追踪），两种协议共用同一经理追加上限，员工无绕额度入口。</p>
        </div>
        {role === 'employee' && <Btn variant="primary" onClick={() => setWizard(true)}>＋ 发起改程申请</Btn>}
      </div>

      <div className="stat-grid mb-16">
        <div className="stat-card accent-blue"><div className="label">改程单总数</div><div className="value">{counts?.total ?? '—'}</div><div className="sub">申请→经理→财务→执行→差额→关单</div></div>
        <div className="stat-card accent-orange"><div className="label">待经理批准</div><div className="value">{counts?.submitted ?? '—'}</div><div className="sub">确认公务范围与最高追加成本</div></div>
        <div className="stat-card accent-red"><div className="label">异常/追踪中</div><div className="value">{counts?.attention ?? '—'}</div><div className="sub">未知操作 / 退款追踪 / 双票待处置</div></div>
        <div className="stat-card accent-purple"><div className="label">待出纳差额</div><div className="value">{counts?.funds_pending ?? '—'}</div><div className="sub">ticket_topup 一笔净差额</div></div>
        <div className="stat-card accent-green"><div className="label">已关单</div><div className="value">{counts?.completed ?? '—'}</div><div className="sub">票证/资金/待办全部清结</div></div>
      </div>

      <Card title="退改签办理台" extra={<span className="small muted">数据来自 /api/tickets/queue，操作后自动刷新</span>}>
        <Tabs active={tab} onChange={setTab} tabs={tabs} />
        {queue.loading ? <Loading /> : tab === 'tickets' ? <TicketLibrary /> : list.length === 0 ? <Empty text="暂无改程单" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr>
                <th>改程单号</th><th>员工/旅客</th><th>原票 → 新行程</th><th>协议</th><th className="num">经理上限</th>
                <th className="num">净追加</th><th>状态</th><th>待办</th><th>操作</th>
              </tr></thead>
              <tbody>
                {list.map((c) => (
                  <tr key={c.id} className="clickable" onClick={() => setDetailId(c.id)}>
                    <td className="mono small">{c.code}<div className="small muted">{fmtDateTime(c.created_at)}</div></td>
                    <td>{c.employee?.name ?? c.passenger_name}<div className="small muted">{c.passenger_name}</div></td>
                    <td className="small">
                      <span className="mono">{c.old_ticket?.ticket_no}</span>
                      <div>{c.old_ticket ? `${c.old_ticket.segments[0]?.from_station}→${c.old_ticket.segments[0]?.to_station} ${c.old_ticket.segments[0]?.service_date}` : '—'}</div>
                      {c.new_ticket && <div style={{ color: 'var(--green)' }}>→ <span className="mono">{c.new_ticket.ticket_no}</span></div>}
                    </td>
                    <td>{c.protocol === 'atomic_swap' ? '原子换票' : c.protocol === 'buy_refund' ? '先买后退' : <span className="muted">未选定</span>}</td>
                    <td className="num">{c.max_additional_cents != null ? fmtMoney(c.max_additional_cents) : '—'}</td>
                    <td className="num"><b>{c.net_additional_cents ? fmtMoney(c.net_additional_cents) : '—'}</b>
                      {c.private_bear_cents > 0 && <div className="small" style={{ color: 'var(--orange)' }}>私人 {fmtMoney(c.private_bear_cents)}</div>}
                    </td>
                    <td><Pill status={c.status} text={c.status_label} /></td>
                    <td>{c.todos.filter((t) => t.status === 'open').length > 0
                      ? <span className="pill pill-orange">{c.todos.filter((t) => t.status === 'open').length} 项待办</span>
                      : <span className="small muted">无</span>}</td>
                    <td className="nowrap" onClick={(e) => e.stopPropagation()}>
                      <Btn size="sm" variant="ghost" onClick={() => setDetailId(c.id)}>办理/详情</Btn>
                      {tab === 'cashier' && c.topup_payment && c.topup_payment.status === 'pending' && (
                        <Btn size="sm" variant="success" onClick={() => nav('/cashier')}>去出纳执行</Btn>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {tab === 'cashier' && isCashier && <CashierTopups payments={topups} onChanged={queue.reload} />}

      <Card title="两种执行协议与标准演算（题目样例，可在详情资金链复算）" className="mt-16">
        <div className="grid grid-2">
          <div className="notice notice-info" style={{ marginBottom: 0 }}>
            <b>① 原子换票（公司标准协议）</b><br />
            旧票 1000 全额抵扣；新标准价 1200；变更费 100（<b>不收</b>退票费）。<br />
            补款 = 1200 + 100 − 1000 = <b>300 元一笔</b>；最终出行成本 = 1000 + 300 = <b>1300 元</b>。<br />
            优点：少垫资、不出现两张都有效；不能享用新购促销。接口明确拒绝时旧票仍有效，未知时查同一操作。
          </div>
          <div className="notice notice-warn" style={{ marginBottom: 0 }}>
            <b>② 先买后退（票务端另提供，财务在同一审批单内可选）</b><br />
            先按促销 1100 出新票（员工临时垫 1100）；旧票原路退票扣 100、净退 <b>900</b> 回原刷卡人。<br />
            净追加 = 1100 − 900 = <b>200 元</b>；最终成本 = 1000 + 200 = <b>1200 元</b>（省 100）。<br />
            代价：两笔资金动作、1100 临时占用、退票未结时双票与退款追踪；退款未知不认回款、失败保双票待办。
          </div>
        </div>
        <Notice tone="info" >经理准追加最多 400 元：两种协议净追加（300 / 200）均在额度内；执行时后端逐笔校验，超上限返回 <code>cap_exceeded</code>，员工没有切换按钮绕额度。</Notice>
      </Card>

      {wizard && <NewChangeWizard onClose={() => setWizard(false)} onCreated={(id) => { setWizard(false); queue.reload(); setDetailId(id) }} />}
    </div>
  )
}

// ---------------------------------------------------------------- 票证库

function TicketLibrary() {
  const { user } = useAuth()
  const tickets = useApi(() => api.get<{ tickets: Ticket[] }>('/api/tickets/tickets'), [])
  if (tickets.loading) return <Loading />
  const list = tickets.data?.tickets ?? []
  return (
    <div className="table-wrap">
      <table className="tbl">
        <thead><tr><th>票号（稳定）</th><th>旅客</th><th>路线/日期/区段</th><th className="num">票面/实付</th><th>原刷卡卡</th><th>状态</th></tr></thead>
        <tbody>
          {list.map((t) => (
            <tr key={t.id}>
              <td className="mono small">{t.ticket_no}<div className="small muted">{t.title}</div></td>
              <td>{t.passenger_name}<div className="small muted">{t.kind} · {t.provider}</div></td>
              <td className="small">
                {t.segments.map((s) => (
                  <div key={s.id} className="flex items-center gap-8" style={{ marginBottom: 2 }}>
                    <Pill status={s.status} />
                    <span>{s.service_date} {s.from_station}→{s.to_station} {s.carrier_no && `(${s.carrier_no})`}</span>
                    <span className="mono muted">{fmtMoney(s.price_cents)}</span>
                    {s.scope_hint === 'private' && <Pill status="orange" text="私人" />}
                  </div>
                ))}
              </td>
              <td className="num">{fmtMoney(t.face_total_cents)}<div className="small muted">实付 {fmtMoney(t.paid_cents)}</div></td>
              <td className="small" style={{ maxWidth: 220 }}>{t.payer_card_label || '—'}</td>
              <td><Pill status={t.status} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="small muted mt-8">当前身份：{user?.name}（{user?.role}）；员工仅见本人票证，经理可见直属团队，财务/出纳/管理员见全部。</div>
    </div>
  )
}

// ---------------------------------------------------------------- 出纳差额队列

function CashierTopups({ payments, onChanged }: { payments: PaymentOrder[]; onChanged: () => void }) {
  const toast = useToast()
  const [busy, setBusy] = useState<number | null>(null)
  async function act(p: PaymentOrder, action: 'execute' | 'query', script = 'normal') {
    setBusy(p.id)
    try {
      const r = await api.post<{ payment: PaymentOrder }>(`/api/cashier/payments/${p.id}/${action}`,
        action === 'execute' ? { sim_script: script } : {})
      toast.push({ type: r.payment.status === 'succeeded' ? 'success' : 'info',
        text: `${p.code} ${action === 'execute' ? '执行' : '查询'} → ${r.payment.status}${r.payment.gateway_ref ? `（${r.payment.gateway_ref}）` : ''}` })
      onChanged()
    } catch (e) { toast.push({ type: 'error', text: (e as Error).message }) } finally { setBusy(null) }
  }
  if (payments.length === 0) return <Card title="出纳差额付款（ticket_topup）" className="mt-16"><Empty text="暂无改程差额付款指令" /></Card>
  return (
    <Card title="出纳 · 改程差额处理（复用统一收付款通道：未知只查原单）" className="mt-16">
      <Notice tone="info">改程差额是审批/出票/退款轧差后的<b>唯一一笔</b>公司补款；执行成功后台账写入「借应付员工 / 贷公司资金」并把改程单推进到 funds_settled。</Notice>
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>付款单号</th><th>关联改程</th><th>对方</th><th className="num">金额</th><th>状态</th><th>流水/回执</th><th>操作</th></tr></thead>
          <tbody>
            {payments.map((p) => (
              <tr key={p.id}>
                <td className="mono small">{p.code}<div className="small muted">{PAYMENT_KIND_LABEL[p.kind]}</div></td>
                <td className="mono small">{p.ticket_change_id ?? '—'}</td>
                <td>{p.employee_name}</td>
                <td className="num"><b>{fmtMoney(p.amount_cents)}</b></td>
                <td><Pill status={p.status} />{p.status === 'unknown' && <div className="small muted">已查 {p.query_count} 次</div>}</td>
                <td className="mono small">{p.gateway_ref || p.receipt_ref || '—'}</td>
                <td className="nowrap">
                  {p.status === 'pending' && (
                    <Btn size="sm" variant="success" disabled={busy === p.id} onClick={() => act(p, 'execute')}>执行（正常）</Btn>
                  )}
                  {p.status === 'unknown' && <Btn size="sm" variant="warn" disabled={busy === p.id} onClick={() => act(p, 'query')}>查询渠道</Btn>}
                  {p.status === 'failed' && <span className="small" style={{ color: 'var(--red)' }}>{p.fail_reason}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}

// ---------------------------------------------------------------- 发起改程向导

interface WizardTarget {
  date: string; from: string; to: string; carrier: string; scope: 'business' | 'private'; priceYuan: string
}

function NewChangeWizard({ onClose, onCreated }: { onClose: () => void; onCreated: (id: number) => void }) {
  const toast = useToast()
  const ticketsApi = useApi(() => api.get<{ tickets: Ticket[] }>('/api/tickets/tickets'), [])
  const [ticketId, setTicketId] = useState<number | null>(null)
  const [selectedSegs, setSelectedSegs] = useState<Record<number, boolean>>({})
  const [targets, setTargets] = useState<WizardTarget[]>([])
  const [privates, setPrivates] = useState<WizardTarget[]>([])
  const [reason, setReason] = useState('')
  const [quote, setQuote] = useState<TicketQuote | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  const ticket = useMemo(() => (ticketsApi.data?.tickets ?? []).find((t) => t.id === ticketId) ?? null,
    [ticketsApi.data, ticketId])
  const availableSegs = ticket?.segments.filter((s) => s.status === 'available') ?? []
  const usedSegs = ticket?.segments.filter((s) => s.status !== 'available') ?? []
  const selectedIds = Object.entries(selectedSegs).filter(([, v]) => v).map(([k]) => Number(k))

  function pickTicket(id: number) {
    setTicketId(id); setQuote(null); setError(null)
    const t = (ticketsApi.data?.tickets ?? []).find((x) => x.id === id)
    const avail = t?.segments.filter((s) => s.status === 'available') ?? []
    const sel: Record<number, boolean> = {}
    avail.forEach((s) => { sel[s.id] = true })
    setSelectedSegs(sel)
    setTargets(avail.map((s) => ({ date: s.service_date, from: s.from_station, to: s.to_station, carrier: s.carrier_no, scope: 'business', priceYuan: '' })))
    setPrivates([])
  }
  function toggleSeg(id: number, checked: boolean) {
    setSelectedSegs((m) => ({ ...m, [id]: checked }))
    const seg = ticket?.segments.find((s) => s.id === id)
    if (checked && seg && !targets.some((t) => t.from === seg.from_station && t.date === seg.service_date)) {
      setTargets((ts) => [...ts, { date: seg.service_date, from: seg.from_station, to: seg.to_station, carrier: seg.carrier_no, scope: 'business', priceYuan: '' }])
    }
    setQuote(null)
  }
  function updateTarget(i: number, patch: Partial<WizardTarget>) {
    setTargets((ts) => ts.map((t, j) => (j === i ? { ...t, ...patch } : t)))
  }
  function addPrivate() {
    setPrivates((p) => [...p, { date: '', from: '', to: '', carrier: '', scope: 'private', priceYuan: '' }])
  }

  async function makeQuote() {
    setError(null); setQuote(null); setBusy(true)
    try {
      if (!ticket) throw new Error('请先选择原票证')
      if (selectedIds.length === 0) throw new Error('请至少选择一个要改的可用区段')
      if (targets.length === 0) throw new Error('请填写新行程')
      const target_segments = [
        ...targets.map((t) => ({ service_date: t.date, from_station: t.from, to_station: t.to, carrier_no: t.carrier, scope: 'business' as const })),
        ...privates.filter((p) => p.date && p.from && p.to).map((p) => ({
          service_date: p.date, from_station: p.from, to_station: p.to, carrier_no: p.carrier,
          scope: 'private' as const, price_cents: yuanToCents(p.priceYuan || '0') })),
      ]
      const r = await api.post<{ quote: TicketQuote }>('/api/tickets/quotes', {
        ticket_id: ticket.id, operated_segment_ids: selectedIds, target_segments,
      })
      setQuote(r.quote)
      toast.push({ type: 'success', text: `报价 ${r.quote.quote_no} 已生成（${10} 分钟有效）` })
    } catch (e) { setError(e) } finally { setBusy(false) }
  }

  async function submit() {
    setError(null); setBusy(true)
    try {
      if (!quote) throw new Error('请先获取报价并核对两种协议演算')
      if (reason.trim().length < 4) throw new Error('请填写改期原因（至少 4 个字）')
      const r = await api.post<{ change: TicketChange }>('/api/ticket-changes', {
        quote_no: quote.quote_no, reason: reason.trim(),
      })
      toast.push({ type: 'success', text: `改程单 ${r.change.code} 已提交，等待经理追加批准` })
      onCreated(r.change.id)
    } catch (e) { setError(e) } finally { setBusy(false) }
  }

  return (
    <Modal open onClose={onClose} title="发起差旅改程申请（员工）" wide>
      {ticketsApi.loading ? <Loading /> : (
        <div style={{ display: 'grid', gap: 14 }}>
          <Field label="① 选择本人名下原票证（稳定票号 / 旅客 / 区段）" required>
            <Select value={ticketId ?? ''} onChange={(e) => pickTicket(Number(e.target.value))}>
              <option value="" disabled>请选择票证…</option>
              {(ticketsApi.data?.tickets ?? []).map((t) => (
                <option key={t.id} value={t.id}>{t.ticket_no}｜{t.passenger_name}｜{t.title}｜{t.status}</option>
              ))}
            </Select>
          </Field>
          {ticket && (
            <>
              <div className="card" style={{ boxShadow: 'none', border: '1px solid var(--border)' }}>
                <div className="small muted mb-8">票证 {ticket.ticket_no}，实付 {fmtMoney(ticket.paid_cents)}，原刷卡卡：{ticket.payer_card_label}</div>
                <Field label="② 选择本次办理的区段（已使用/已退/已换区段不可选；含已用区段时只能按未用区段办理）">
                  <div style={{ display: 'grid', gap: 6 }}>
                    {ticket.segments.map((s) => {
                      const usable = s.status === 'available'
                      const checked = !!selectedSegs[s.id]
                      return (
                        <label key={s.id} className="checkline" style={{ opacity: usable ? 1 : 0.65 }}>
                          <input type="checkbox" disabled={!usable} checked={checked}
                            onChange={(e) => toggleSeg(s.id, e.target.checked)} />
                          <Pill status={s.status} />
                          <span className="mono small">{s.service_date} {s.from_station}→{s.to_station} {s.carrier_no}</span>
                          <span className="muted small">{fmtMoney(s.price_cents)}</span>
                          {!usable && <span className="small" style={{ color: 'var(--orange)' }}>（{s.status === 'used' ? '已使用，事实保留' : '不可再操作'}）</span>}
                        </label>
                      )
                    })}
                  </div>
                </Field>
              </div>
              <div className="card" style={{ boxShadow: 'none', border: '1px solid var(--border)' }}>
                <div className="field-label">③ 新行程目标（经理批准的是明确旅客 + 明确日期路线，不是任意便宜票）</div>
                {targets.map((t, i) => (
                  <div key={i} className="grid grid-4" style={{ marginBottom: 8, alignItems: 'end' }}>
                    <Field label="新日期"><Input type="date" value={t.date} onChange={(e) => updateTarget(i, { date: e.target.value })} /></Field>
                    <Field label="出发"><Input value={t.from} onChange={(e) => updateTarget(i, { from: e.target.value })} /></Field>
                    <Field label="到达"><Input value={t.to} onChange={(e) => updateTarget(i, { to: e.target.value })} /></Field>
                    <Field label="车次/航班"><Input value={t.carrier} onChange={(e) => updateTarget(i, { carrier: e.target.value })} /></Field>
                  </div>
                ))}
                {privates.map((p, i) => (
                  <div key={`p${i}`} className="grid grid-4" style={{ marginBottom: 8, alignItems: 'end' }}>
                    <Field label="私人延行日期"><Input type="date" value={p.date} onChange={(e) => setPrivates((ps) => ps.map((x, j) => j === i ? { ...x, date: e.target.value } : x))} /></Field>
                    <Field label="私人段出发"><Input value={p.from} onChange={(e) => setPrivates((ps) => ps.map((x, j) => j === i ? { ...x, from: e.target.value } : x))} /></Field>
                    <Field label="私人段到达"><Input value={p.to} onChange={(e) => setPrivates((ps) => ps.map((x, j) => j === i ? { ...x, to: e.target.value } : x))} /></Field>
                    <Field label="私人段价格(元)"><Input inputMode="decimal" placeholder="如 200" value={p.priceYuan} onChange={(e) => setPrivates((ps) => ps.map((x, j) => j === i ? { ...x, priceYuan: e.target.value } : x))} /></Field>
                  </div>
                ))}
                <Btn size="sm" variant="ghost" onClick={addPrivate}>＋ 添加私人延行段（个人承担，不进公司追加额度）</Btn>
              </div>
              <Field label="④ 改期原因" required>
                <Textarea rows={3} placeholder="例如：成都项目主体验收延期，需将回程由 12/10 改至 12/12；去程已乘不变" value={reason} onChange={(e) => setReason(e.target.value)} />
              </Field>
              <div className="flex gap-8">
                <Btn variant="primary" disabled={busy} onClick={makeQuote}>{busy ? '报价中…' : '⑤ 向虚构票务端报价（两协议演算）'}</Btn>
              </div>
              {error ? <ErrorBox error={error} /> : null}
              {quote && <QuoteCompare quote={quote} />}
              {quote && (
                <div className="flex justify-end gap-8">
                  <Btn variant="ghost" onClick={onClose}>取消</Btn>
                  <Btn variant="success" disabled={busy} onClick={submit}>{busy ? '提交中…' : '⑥ 确认提交改程申请（进入经理审批）'}</Btn>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </Modal>
  )
}

function QuoteCompare({ quote }: { quote: TicketQuote }) {
  return (
    <Card title={`报价演算 ${quote.quote_no}（有效期至 ${fmtDateTime(quote.expires_at)}）`}>
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>项目</th><th className="num">金额</th><th>说明</th></tr></thead>
          <tbody>
            <tr><td>被操作旧区段基础（限所选区段）</td><td className="num">{fmtMoney(quote.old_base_cents)}</td><td className="small muted">含已用去程时仅计未用区段</td></tr>
            <tr><td>原路退票手续费 / 净退</td><td className="num">{fmtMoney(quote.refund_fee_cents)} / {fmtMoney(quote.refund_net_cents)}</td><td className="small muted">先买后退协议用；原子换票不收此费</td></tr>
            <tr><td>新行程标准价 / 新购促销价（公务）</td><td className="num">{fmtMoney(quote.business_standard_cents)} / {fmtMoney(quote.business_promo_cents)}</td><td className="small muted">原子用标准价；先买后退用促销</td></tr>
            <tr><td>私人延行段（个人承担）</td><td className="num">{fmtMoney(quote.private_cents)}</td><td className="small muted">不进经理追加额度、不报销</td></tr>
            <tr style={{ background: 'var(--primary-soft)' }}><td><b>原子换票：净追加（标准价+变更费−旧基础）</b></td><td className="num"><b>{fmtMoney(quote.atomic_topup_cents)}</b></td><td className="small">一笔补款；变更费 {fmtMoney(quote.atomic_change_fee_cents)}</td></tr>
            <tr style={{ background: 'var(--orange-soft)' }}><td><b>先买后退：垫资 / 净追加（促销−净退）</b></td><td className="num"><b>{fmtMoney(quote.buy_advance_cents)} / {fmtMoney(quote.buy_net_add_cents)}</b></td><td className="small">先付全额、退款到账后轧差</td></tr>
          </tbody>
        </table>
      </div>
      <Notice tone="info">经理将批准最高追加成本；执行时所选协议的净追加不得超过该上限。样例中上限 400 元，两种演算（300 / 200）均满足。</Notice>
    </Card>
  )
}

// ---------------------------------------------------------------- 改程详情

function TicketDetail({ id, onBack, onChanged }: { id: number; onBack: () => void; onChanged: () => void }) {
  const { user } = useAuth()
  const toast = useToast()
  const { data, loading, reload } = useApi(() => api.get<{ change: TicketChange }>(`/api/ticket-changes/${id}`), [id])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const ch = data?.change

  const isFinance = user!.role === 'finance' || user!.role === 'admin'
  const isCashier = user!.role === 'cashier' || user!.role === 'admin'
  const isManager = user!.role === 'manager' || user!.role === 'admin'
  const isOwner = ch?.employee_id === user!.id

  async function run(fn: () => Promise<any>, ok: string) {
    setError(null); setBusy(true)
    try { await fn(); toast.push({ type: 'success', text: ok }); await reload(); onChanged() }
    catch (e) { setError(e); toast.push({ type: 'error', text: (e as Error).message }) }
    finally { setBusy(false) }
  }

  if (loading || !ch) return <Loading />

  return (
    <div>
      <div className="flex items-center gap-12 mb-12">
        <Btn size="sm" variant="ghost" onClick={onBack}>← 返回列表</Btn>
        <h2 style={{ fontSize: 18 }} className="mono">{ch.code}</h2>
        <Pill status={ch.status} text={ch.status_label} />
        <div className="grow" />
        {ch.original_report && <a className="btn btn-ghost btn-sm" href={`/reports/${ch.original_report.id}`} target="_blank" rel="noreferrer">原报销单 {ch.original_report.code} ↗</a>}
        {ch.change_report && <a className="btn btn-ghost btn-sm" href={`/reports/${ch.change_report.id}`} target="_blank" rel="noreferrer">改程追加报销 {ch.change_report.code} ↗</a>}
      </div>

      {error ? <ErrorBox error={error} /> : null}

      <div className="grid" style={{ gridTemplateColumns: '1fr 1fr', gap: 16 }}>
        <Card title="申请与审批">
          <dl className="kv-grid">
            <div className="kv"><dt>员工</dt><dd>{ch.employee?.name}（{ch.employee?.department}）</dd></div>
            <div className="kv"><dt>批准旅客</dt><dd><b>{ch.passenger_name}</b>（明确自然人，非任意票）</dd></div>
            <div className="kv"><dt>改期原因</dt><dd>{ch.reason}</dd></div>
            <div className="kv"><dt>经理批准</dt><dd>{ch.approver_name ? `${ch.approver_name} · ${fmtDateTime(ch.approved_at)}` : '—'}</dd></div>
            <div className="kv"><dt>最高追加成本</dt><dd><b>{ch.max_additional_cents != null ? fmtMoney(ch.max_additional_cents) : '—'}</b></dd></div>
            <div className="kv" style={{ gridColumn: '1 / -1' }}><dt>公务范围（批准目标）</dt><dd className="small">
              {(ch.manager_scope.target_segments ?? ch.target ?? []).map((t: any, i: number) => (
                <div key={i} className="mono">{t.service_date} {t.from_station}→{t.to_station}{t.carrier_no ? ` ${t.carrier_no}` : ''} {t.scope === 'private' ? <Pill status="orange" text="私人" /> : null}</div>
              ))}
              {ch.manager_note && <div className="muted mt-8">经理备注：{ch.manager_note}</div>}
            </dd></div>
            <div className="kv"><dt>财务核对</dt><dd>{ch.verifier_name ? `${ch.verifier_name} · ${fmtDateTime(ch.verified_at)}` : '—'}</dd></div>
            <div className="kv"><dt>执行协议</dt><dd>{ch.protocol === 'atomic_swap' ? '原子换票（标准价）' : ch.protocol === 'buy_refund' ? '先买后退（促销）' : '未选定'}</dd></div>
          </dl>
          {ch.reject_reason && <Notice tone="blocked">驳回/取消原因：{ch.reject_reason}</Notice>}

          {isManager && ch.status === 'submitted' && <ManagerApprovePanel busy={busy} onApprove={(cap, note) => run(
            () => api.post(`/api/ticket-changes/${ch.id}/manager-approve`, { max_additional_cents: cap, note }), '经理已批准公务范围与追加上限')}
            onReject={(reason) => run(() => api.post(`/api/ticket-changes/${ch.id}/manager-reject`, { reason }), '已驳回改程申请')} />}
          {isFinance && ch.status === 'manager_approved' && <FinanceExecutePanel ch={ch} busy={busy} run={run} reload={reload} onChanged={onChanged} />}
          {isFinance && (ch.status === 'finance_verified' || ch.status === 'op_rejected') && <RetryExecutePanel ch={ch} busy={busy} run={run} />}
          {isOwner && ['submitted', 'manager_approved', 'op_rejected'].includes(ch.status) && (
            <CancelPanel busy={busy} onCancel={(reason) => run(() => api.post(`/api/ticket-changes/${ch.id}/cancel`, { reason }), '改程单已取消')} />
          )}
        </Card>

        <Card title="最终费用分解（旧基础不重报）">
          <CostBreakdown ch={ch} />
        </Card>
      </div>

      <Card title="票证链：旧票 → 新票（区段状态全程保留）" className="mt-16">
        <TicketChain ch={ch} />
      </Card>

      <div className="grid mt-16" style={{ gridTemplateColumns: '1fr 1fr', gap: 16 }}>
        <Card title="资金链：原票报销关联 · 退款追踪 · 出纳差额">
          <FundChain ch={ch} isCashier={isCashier} busy={busy} run={run} reload={reload} />
        </Card>
        <Card title="责任待办与关单闸门" extra={ch.closure.can_close ? <Pill status="green" text="可关单" /> : <Pill status="orange" text={`${ch.closure.blockers.length} 项阻断`} />}>
          <TodosPanel ch={ch} isFinance={isFinance} busy={busy} run={run} />
          {isFinance && (ch.status === 'funds_settled' || ch.closure.can_close) && ch.status !== 'completed' && (
            <div className="mt-12"><Btn variant="success" disabled={busy || !ch.closure.can_close}
              title={ch.closure.can_close ? '' : ch.closure.blockers.map((b) => b.message).join('；')}
              onClick={() => run(() => api.post(`/api/ticket-changes/${ch.id}/close`, {}), '改程单已关单')}>
              🔒 财务关单
            </Btn></div>
          )}
          {ch.status === 'completed' && <Notice tone="success">改程单已关单（{fmtDateTime(ch.closed_at)}）；票证、资金、退款与待办全部清结，台账试算平衡。</Notice>}
        </Card>
      </div>

      <Card title="票务端操作流水（按原操作号可查结果）" className="mt-16">
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>操作号</th><th>类型</th><th>状态</th><th className="num">金额/费</th><th>回执/流水</th><th>查询</th><th>时间</th></tr></thead>
            <tbody>
              {ch.ops.length === 0 && <tr><td colSpan={7} className="muted">暂无票务操作</td></tr>}
              {ch.ops.map((o) => (
                <tr key={o.id}>
                  <td className="mono small">{o.op_no}{o.fail_reason && <div className="small" style={{ color: 'var(--red)' }}>{o.fail_reason}</div>}</td>
                  <td>{TICKET_OP_TYPE_LABEL[o.op_type] ?? o.op_type}</td>
                  <td><Pill status={o.status} />{o.status === 'unknown' && <div className="small muted">已查 {o.query_count} 次 / step {o.sim_step}</div>}</td>
                  <td className="num small">{fmtMoney(o.amount_cents)}{o.fee_cents > 0 && <div className="muted">费 {fmtMoney(o.fee_cents)}</div>}</td>
                  <td className="mono small">{o.gateway_ref || o.receipt_ref || '—'}</td>
                  <td className="nowrap">
                    {o.status === 'unknown' && (
                      <Btn size="sm" variant="warn" disabled={busy}
                        onClick={() => run(() => api.post(`/api/ticket-changes/${ch.id}/query`, { op_id: o.id }), '已按原操作号查询并对账')}>查询原操作</Btn>
                    )}
                  </td>
                  <td className="nowrap small">{fmtDateTime(o.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}

// ---------------------------------------------------------------- 详情子面板

function ManagerApprovePanel({ busy, onApprove, onReject }: {
  busy: boolean; onApprove: (capCents: number, note: string) => void; onReject: (reason: string) => void
}) {
  const [cap, setCap] = useState('400')
  const [note, setNote] = useState('')
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  return (
    <div className="mt-12" style={{ borderTop: '1px dashed var(--border)', paddingTop: 12 }}>
      <div className="field-label mb-8">经理追加批准（确认公务范围 + 最高追加成本）</div>
      <div className="grid grid-2">
        <Field label="最高追加成本（元，净追加口径）"><Input inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)} /></Field>
        <Field label="批准备注"><Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="明确旅客与行程目标" /></Field>
      </div>
      <div className="flex gap-8 mt-8">
        <Btn variant="success" disabled={busy} onClick={() => onApprove(yuanToCents(cap || '0'), note)}>✅ 批准追加</Btn>
        <Btn variant="danger" disabled={busy} onClick={() => setRejecting(true)}>驳回</Btn>
      </div>
      {rejecting && (
        <div className="mt-12">
          <Field label="驳回原因"><Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <div className="flex gap-8 mt-8">
            <Btn variant="danger" disabled={busy || reason.trim().length < 2} onClick={() => onReject(reason.trim())}>确认驳回</Btn>
            <Btn variant="ghost" onClick={() => setRejecting(false)}>取消</Btn>
          </div>
        </div>
      )}
    </div>
  )
}

function FinanceExecutePanel({ ch, busy, run }: { ch: TicketChange; busy: boolean; run: (fn: () => Promise<any>, ok: string) => void; reload: () => void; onChanged: () => void }) {
  const [protocol, setProtocol] = useState<'atomic_swap' | 'buy_refund'>('atomic_swap')
  const [atomicScript, setAtomicScript] = useState('normal')
  const [issueScript, setIssueScript] = useState('normal')
  const [refundScript, setRefundScript] = useState('normal')
  const [note, setNote] = useState('')
  const cap = ch.max_additional_cents ?? 0
  const quote = ch.quote
  const projected = protocol === 'atomic_swap' ? quote?.atomic_topup_cents ?? 0 : quote?.buy_net_add_cents ?? 0
  const overCap = projected > cap

  async function execute() {
    await run(async () => {
      await api.post(`/api/ticket-changes/${ch.id}/finance-verify`, { protocol, note })
      if (protocol === 'atomic_swap') {
        await api.post(`/api/ticket-changes/${ch.id}/execute-atomic`, { sim_script: atomicScript })
      } else {
        await api.post(`/api/ticket-changes/${ch.id}/execute-buy-refund`, { issue_script: issueScript, refund_script: refundScript })
      }
    }, protocol === 'atomic_swap' ? '财务核票并完成原子换票' : '财务核票并完成先买后退办理')
  }

  return (
    <div className="mt-12" style={{ borderTop: '1px dashed var(--border)', paddingTop: 12 }}>
      <div className="field-label mb-8">财务核对原票资金并选定执行协议（申请审批链已完整，执行不绕额度）</div>
      <div className="grid grid-2">
        <Field label="执行协议">
          <Select value={protocol} onChange={(e) => setProtocol(e.target.value as any)}>
            <option value="atomic_swap">原子换票（标准价，补 {fmtMoney(quote?.atomic_topup_cents)}，推荐）</option>
            <option value="buy_refund">先买后退（促销，净追加 {fmtMoney(quote?.buy_net_add_cents)}，需垫资）</option>
          </Select>
        </Field>
        <Field label="财务核对备注"><Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="原票实付/已报销/可退/手续费已核" /></Field>
      </div>
      {protocol === 'atomic_swap' ? (
        <Field label="票务端原子换票模拟返回（演示异常分支）" hint="选 reject 可验证旧票仍有效；unknown_then_ok 需在流水区查两次">
          <Select value={atomicScript} onChange={(e) => setAtomicScript(e.target.value)}>
            {SCRIPT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </Select>
        </Field>
      ) : (
        <div className="grid grid-2">
          <Field label="新出票模拟返回"><Select value={issueScript} onChange={(e) => setIssueScript(e.target.value)}>
            {SCRIPT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </Select></Field>
          <Field label="原票退款模拟返回"><Select value={refundScript} onChange={(e) => setRefundScript(e.target.value)}>
            {SCRIPT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </Select></Field>
        </div>
      )}
      {overCap && <Notice tone="blocked">该协议净追加 {fmtMoney(projected)} 超过经理上限 {fmtMoney(cap)}，后端将拒绝（cap_exceeded）。</Notice>}
      <Btn variant="primary" disabled={busy || overCap} onClick={execute}>🧾 核对并真实办理</Btn>
    </div>
  )
}

function RetryExecutePanel({ ch, busy, run }: { ch: TicketChange; busy: boolean; run: (fn: () => Promise<any>, ok: string) => void }) {
  const [script, setScript] = useState('normal')
  const protocol = ch.protocol ?? 'atomic_swap'
  return (
    <div className="mt-12" style={{ borderTop: '1px dashed var(--border)', paddingTop: 12 }}>
      <Notice tone="warn">上一次票务操作未成功/被拒（旧票状态以票证链为准）。可在核对报价仍有效后按同一协议重新办理；若报价过期请先由员工/财务「重新报价」。</Notice>
      <Field label="重试模拟返回"><Select value={script} onChange={(e) => setScript(e.target.value)}>
        {SCRIPT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </Select></Field>
      <Btn variant="warn" disabled={busy} onClick={() => run(() => protocol === 'atomic_swap'
        ? api.post(`/api/ticket-changes/${ch.id}/execute-atomic`, { sim_script: script })
        : api.post(`/api/ticket-changes/${ch.id}/execute-buy-refund`, { issue_script: script, refund_script: script }),
        '已按原协议重新办理')}>
        重新办理（{protocol === 'atomic_swap' ? '原子换票' : '先买后退'}）
      </Btn>
      <RequoteButton ch={ch} busy={busy} run={run} />
    </div>
  )
}

function RequoteButton({ ch, busy, run }: { ch: TicketChange; busy: boolean; run: (fn: () => Promise<any>, ok: string) => void }) {
  return <Btn size="sm" variant="ghost" disabled={busy} style={{ marginLeft: 8 }}
    onClick={() => run(() => api.post(`/api/ticket-changes/${ch.id}/requote`, {}), '已重新报价（新报价 10 分钟有效）')}>重新报价</Btn>
}

function CancelPanel({ busy, onCancel }: { busy: boolean; onCancel: (reason: string) => void }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  return (
    <div className="mt-12" style={{ borderTop: '1px dashed var(--border)', paddingTop: 12 }}>
      {!open ? <Btn size="sm" variant="ghost" disabled={busy} onClick={() => setOpen(true)}>取消该改程申请</Btn> : (
        <>
          <Field label="取消原因（已进入真实出票/换票/退款后不可取消，请走退款/双票处置链）">
            <Input value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
          <div className="flex gap-8 mt-8">
            <Btn size="sm" variant="danger" disabled={busy || !reason.trim()} onClick={() => onCancel(reason.trim())}>确认取消</Btn>
            <Btn size="sm" variant="ghost" onClick={() => setOpen(false)}>返回</Btn>
          </div>
        </>
      )}
    </div>
  )
}

function CostBreakdown({ ch }: { ch: TicketChange }) {
  const q = ch.quote
  const oldPaid = ch.old_ticket?.paid_cents ?? ch.old_base_cents
  const finalBusiness = oldPaid + ch.net_additional_cents
  return (
    <div>
      <div className="table-wrap">
        <table className="tbl">
          <tbody>
            <tr><td>旧票实际付款（原刷卡/已报销基础，不重报）</td><td className="num"><b>{fmtMoney(oldPaid)}</b></td></tr>
            <tr><td>本次操作区段基础（限所选未用区段）</td><td className="num">{fmtMoney(ch.old_base_cents)}</td></tr>
            {q && <tr><td>票务手续费（退票 {fmtMoney(q.refund_fee_cents)} / 原子变更费 {fmtMoney(q.atomic_change_fee_cents)}）</td>
              <td className="num small">按协议只计其中一项</td></tr>}
            {ch.confirmed_refund_cents > 0 && <tr><td>真实退款已确认（原路退回原刷卡人）</td><td className="num" style={{ color: 'var(--green)' }}>− {fmtMoney(ch.confirmed_refund_cents)}</td></tr>}
            {ch.expected_refund_cents > 0 && ch.confirmed_refund_cents === 0 && (
              <tr><td>应退（回复未知，<b>未认回款</b>）</td><td className="num" style={{ color: 'var(--orange)' }}>{fmtMoney(ch.expected_refund_cents)}</td></tr>)}
            <tr><td>本次净追加（公司最终补/调整）</td><td className="num"><b>{fmtMoney(ch.net_additional_cents || (ch.protocol ? 0 : 0))}</b></td></tr>
            {ch.private_bear_cents > 0 && <tr><td>私人延行/私人区段（个人承担，可读分解）</td><td className="num" style={{ color: 'var(--orange)' }}>{fmtMoney(ch.private_bear_cents)}</td></tr>}
            <tr style={{ background: 'var(--green-soft)' }}><td><b>公务出行最终净成本（旧基础 + 净追加）</b></td><td className="num"><b style={{ fontSize: 16 }}>{fmtMoney(finalBusiness)}</b></td></tr>
          </tbody>
        </table>
      </div>
      <Notice tone="info">原票已报销的 {fmtMoney(oldPaid)} 只作原有基础保留在原报销单；改程增量经「改程追加报销单 + ticket_topup 付款 + 复式分录」调整到真实净成本，有新票不等于钱票结清。</Notice>
    </div>
  )
}

function TicketChain({ ch }: { ch: TicketChange }) {
  const old = ch.old_ticket
  const neu = ch.new_ticket
  return (
    <div className="grid" style={{ gridTemplateColumns: '1fr 40px 1fr', alignItems: 'start', gap: 8 }}>
      <TicketBox title="旧票" t={old} highlight={false} />
      <div style={{ textAlign: 'center', fontSize: 22, paddingTop: 40 }}>➡️</div>
      {neu ? <TicketBox title="新票" t={neu} highlight /> : (
        <div className="card" style={{ boxShadow: 'none', borderStyle: 'dashed' }}>
          <div className="card-body"><Empty text="新票尚未出具（等待执行/查询对账）" /></div>
        </div>
      )}
    </div>
  )
}

function TicketBox({ title, t, highlight }: { title: string; t: Ticket | null | undefined; highlight: boolean }) {
  if (!t) return <Empty text="票证缺失" />
  return (
    <div className="card" style={{ boxShadow: highlight ? 'var(--shadow)' : 'none', borderColor: highlight ? 'var(--green)' : 'var(--border)' }}>
      <div className="card-head"><h3>{title} · <span className="mono">{t.ticket_no}</span></h3><Pill status={t.status} /></div>
      <div className="card-body">
        <div className="small muted mb-8">{t.title}｜旅客 <b>{t.passenger_name}</b>｜实付 {fmtMoney(t.paid_cents)}</div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>日期</th><th>路线</th><th>车次</th><th className="num">价格</th><th>区段状态</th></tr></thead>
            <tbody>
              {t.segments.map((s) => (
                <tr key={s.id}>
                  <td className="nowrap small">{s.service_date}</td>
                  <td className="small">{s.from_station}→{s.to_station}{s.scope_hint === 'private' && <Pill status="orange" text="私" />}</td>
                  <td className="mono small">{s.carrier_no || '—'}</td>
                  <td className="num small">{fmtMoney(s.price_cents)}</td>
                  <td><Pill status={s.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="small muted mt-8">原路退款目标卡：{t.payer_card_label || '—'}</div>
      </div>
    </div>
  )
}

function FundChain({ ch, isCashier, busy, run, reload }: {
  ch: TicketChange; isCashier: boolean; busy: boolean
  run: (fn: () => Promise<any>, ok: string) => void; reload: () => void
}) {
  const topup = ch.topup_payment
  return (
    <div>
      <div className="small mb-8">
        原票报销关联：
        {ch.original_report ? <a href={`/reports/${ch.original_report.id}`} target="_blank" rel="noreferrer">{ch.original_report.code}（{ch.original_report.status}）</a> : <span className="muted">未关联报销单</span>}
        {ch.original_line && <span className="muted">｜费用行#{ch.original_line.seq} 核定 {fmtMoney(ch.original_line.recognized_cents ?? 0)}</span>}
        <br />改程追加报销单：
        {ch.change_report ? <a href={`/reports/${ch.change_report.id}`} target="_blank" rel="noreferrer">{ch.change_report.code}（{ch.change_report.status}）</a> : <span className="muted">执行出票/换票后生成</span>}
      </div>

      <div className="field-label mb-8">原票退款追踪（按退款号查询）</div>
      {ch.refunds.length === 0 && <div className="small muted mb-12">暂无退款（原子换票协议不产生退款）。</div>}
      {ch.refunds.map((r: TicketRefund) => (
        <div key={r.id} className="checkline" style={{ borderBottom: '1px dashed var(--border)', padding: '6px 0' }}>
          <div className="grow">
            <div className="flex items-center gap-8 flex-wrap">
              <span className="mono small">{r.refund_no}</span><Pill status={r.status} />
              <span className="small">净退 <b>{fmtMoney(r.net_cents)}</b>（费 {fmtMoney(r.fee_cents)}）</span>
              {r.attempt > 1 && <Pill status="purple" text={`第 ${r.attempt} 次尝试`} />}
            </div>
            <div className="small muted">退回：{r.target_account}；{r.gateway_ref ? `流水 ${r.gateway_ref}` : r.fail_reason || `已查 ${r.query_count} 次`}</div>
          </div>
          {r.status === 'unknown' && (
            <Btn size="sm" variant="warn" disabled={busy}
              onClick={() => run(() => api.post(`/api/ticket-refunds/${r.id}/query`, {}), '退款原号查询完成')}>查询退款</Btn>
          )}
        </div>
      ))}

      <div className="field-label mt-12 mb-8">出纳差额付款（ticket_topup）</div>
      {!topup && <div className="small muted">尚无差额付款指令（票务执行/退款轧差后生成）。</div>}
      {topup && (
        <div className="checkline" style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 10 }}>
          <div className="grow">
            <div className="flex items-center gap-8 flex-wrap">
              <span className="mono small">{topup.code}</span><Pill status={topup.status} />
              <b>{fmtMoney(topup.amount_cents)}</b>
            </div>
            <div className="small muted">{topup.account_label}｜{topup.gateway_ref || topup.receipt_ref || '待渠道'}</div>
          </div>
          {isCashier && topup.status === 'pending' && (
            <Btn size="sm" variant="success" disabled={busy}
              onClick={() => run(() => api.post(`/api/cashier/payments/${topup.id}/execute`, { sim_script: 'normal' }), '差额付款已执行到账')}>执行付款</Btn>
          )}
          {isCashier && topup.status === 'unknown' && (
            <Btn size="sm" variant="warn" disabled={busy}
              onClick={() => run(() => api.post(`/api/cashier/payments/${topup.id}/query`, {}), '渠道查询完成')}>查询渠道</Btn>
          )}
          {!isCashier && topup.status === 'pending' && <span className="small muted">待出纳执行</span>}
        </div>
      )}
      <div className="small muted mt-8">出纳也可在「出纳收付」页对全部付款单（含改程差额）选择模拟脚本执行/查询。</div>
    </div>
  )
}

function TodosPanel({ ch, isFinance, busy, run }: { ch: TicketChange; isFinance: boolean; busy: boolean; run: (fn: () => Promise<any>, ok: string) => void }) {
  const [script, setScript] = useState('normal')
  const open = ch.todos.filter((t) => t.status === 'open')
  const closed = ch.todos.filter((t) => t.status !== 'open')
  return (
    <div>
      {open.length === 0 && <Notice tone="success">没有未关闭责任待办。</Notice>}
      {open.map((t) => (
        <div key={t.id} className="tl-item tone-warn" style={{ marginBottom: 10 }}>
          <div className="tl-title">{TODO_KIND_LABEL[t.kind] ?? t.kind}：{t.title}</div>
          <div className="tl-detail">{t.detail}</div>
          <div className="small muted">责任角色：{t.assignee_name ?? t.assignee_role}｜锚点：<span className="mono">{t.anchor_ref || '—'}</span></div>
          {t.kind === 'dual_decision' && isFinance && ch.status === 'dual_tickets' && (
            <div className="flex gap-8 mt-8 flex-wrap">
              <Btn size="sm" variant="success" disabled={busy}
                onClick={() => run(() => api.post(`/api/ticket-changes/${ch.id}/dual-decision`,
                  { decision: 'keep_both', note: '页面确认：保留两张票，旧票后续使用/再退' }), '已确认保留双票并留痕')}>
                确认保留双票
              </Btn>
              <Select value={script} onChange={(e) => setScript(e.target.value)} style={{ width: 160 }}>
                {SCRIPT_OPTIONS.filter((o) => ['normal', 'unknown_then_ok', 'fail'].includes(o.value)).map((o) =>
                  <option key={o.value} value={o.value}>{o.label}</option>)}
              </Select>
              <Btn size="sm" variant="warn" disabled={busy}
                onClick={() => run(() => api.post(`/api/ticket-changes/${ch.id}/dual-decision`,
                  { decision: 'retry_refund', sim_script: script, note: '页面发起重试退票' }), '已重试原票退款')}>
                重试退票
              </Btn>
            </div>
          )}
        </div>
      ))}
      {closed.map((t) => (
        <div key={t.id} className="small muted" style={{ marginBottom: 6 }}>
          ✅ {TODO_KIND_LABEL[t.kind] ?? t.kind}：{t.title}（{t.resolved_by_name ?? ''} {t.resolve_note ? `— ${t.resolve_note}` : ''}）
        </div>
      ))}
      {ch.closure.blockers.length > 0 && (
        <div className="mt-8">
          {ch.closure.blockers.map((b, i) => (
            <div key={i} className="small" style={{ color: 'var(--red)', marginBottom: 4 }}>⛔ {b.message}</div>
          ))}
        </div>
      )}
    </div>
  )
}
