import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'

export type WorkspaceModuleView = 'Inventory' | 'Customers' | 'Marketing' | 'Inbox' | 'Approvals' | 'Reports' | 'Tasks'
export type WorkspaceOperationKind = 'tasks' | 'report'
type InventoryProduct = {
  id: number
  sku: string
  name: string
  category: string | null
  cost: number
  stock: number
  low_stock_threshold: number
  stock_status: string
  is_demo: boolean
}
type SalesSummary = {
  period_days: number
  sales_count: number
  revenue: number
  units_sold: number
}
type Customer = {
  id: number
  name: string
  email: string | null
  phone: string | null
  notes: string | null
  created_at: string
}
type InboxMessage = {
  id: number
  customer_id: number | null
  sender: string
  subject: string
  message: string
  reply_draft: string | null
  status: 'open' | 'drafted' | 'approved' | 'rejected'
  created_at: string
}
type AgentTask = {
  id: number
  source_agent: string
  title: string
  description: string
  status: 'open' | 'done'
  created_at: string
}
type AgentApproval = {
  id: number
  kind: 'marketing_campaign' | 'inbox_reply'
  source_id: number
  title: string
  content: Record<string, unknown>
  status: 'pending' | 'approved' | 'rejected'
  created_at: string
}
type AgentReport = {
  id: number
  report_type: 'overview' | 'inventory' | 'sales' | 'qa'
  title: string
  content: {
    summary: string
    metrics: Record<string, number>
    highlights: string[]
    data_note: string
  }
  created_at: string
}
type CampaignDraft = {
  campaign_name: string
  product_sku: string
  audience: string
  caption: string
  call_to_action: string
  data_note: string
}

let jsPDFModule: typeof import('jspdf') | null = null

type WorkspaceModulesProps = {
  view: WorkspaceModuleView
  token: string
  products: InventoryProduct[]
  salesSummary: SalesSummary
  campaign: CampaignDraft | null
  agentBusy: boolean
  agentError: string
  agentAnalysis: string
  testSaleId: number | null
  onWorkspaceOperation: (kind: WorkspaceOperationKind, operation: Promise<void>) => void
  onRunInventoryAnalysis: () => void
  onRunMarketing: () => void
}

const EMPTY_CUSTOMER = { name: '', email: '', phone: '', notes: '' }
const EMPTY_INBOX_MESSAGE = { customer_id: '', sender: '', subject: '', message: '' }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isCustomer(value: unknown): value is Customer {
  return isRecord(value) &&
    typeof value.id === 'number' &&
    typeof value.name === 'string' &&
    (typeof value.email === 'string' || value.email === null) &&
    (typeof value.phone === 'string' || value.phone === null) &&
    (typeof value.notes === 'string' || value.notes === null) &&
    typeof value.created_at === 'string'
}

function isInboxMessage(value: unknown): value is InboxMessage {
  return isRecord(value) &&
    typeof value.id === 'number' &&
    (typeof value.customer_id === 'number' || value.customer_id === null) &&
    typeof value.sender === 'string' &&
    typeof value.subject === 'string' &&
    typeof value.message === 'string' &&
    (typeof value.reply_draft === 'string' || value.reply_draft === null) &&
    ['open', 'drafted', 'approved', 'rejected'].includes(String(value.status)) &&
    typeof value.created_at === 'string'
}

function isAgentTask(value: unknown): value is AgentTask {
  return isRecord(value) &&
    typeof value.id === 'number' &&
    typeof value.source_agent === 'string' &&
    typeof value.title === 'string' &&
    typeof value.description === 'string' &&
    ['open', 'done'].includes(String(value.status)) &&
    typeof value.created_at === 'string'
}

function isAgentApproval(value: unknown): value is AgentApproval {
  return isRecord(value) &&
    typeof value.id === 'number' &&
    (value.kind === 'marketing_campaign' || value.kind === 'inbox_reply') &&
    typeof value.source_id === 'number' &&
    typeof value.title === 'string' &&
    isRecord(value.content) &&
    ['pending', 'approved', 'rejected'].includes(String(value.status)) &&
    typeof value.created_at === 'string'
}

function isAgentReport(value: unknown): value is AgentReport {
  return isRecord(value) &&
    typeof value.id === 'number' &&
    ['overview', 'inventory', 'sales', 'qa'].includes(String(value.report_type)) &&
    typeof value.title === 'string' &&
    isRecord(value.content) &&
    typeof value.content.summary === 'string' &&
    isRecord(value.content.metrics) &&
    Object.values(value.content.metrics).every((metric) => typeof metric === 'number') &&
    Array.isArray(value.content.highlights) &&
    value.content.highlights.every((highlight) => typeof highlight === 'string') &&
    typeof value.content.data_note === 'string' &&
    typeof value.created_at === 'string'
}

function responseMessage(payload: unknown): string {
  if (!isRecord(payload)) return 'The server returned an invalid response.'
  if (typeof payload.message === 'string') return payload.message
  if (isRecord(payload.detail) && typeof payload.detail.message === 'string') return payload.detail.message
  if (typeof payload.detail === 'string') return payload.detail
  return 'The request could not be completed.'
}

async function requestJson(path: string, token: string, init?: RequestInit): Promise<unknown> {
  const headers = new Headers(init?.headers)
  headers.set('Accept', 'application/json')
  headers.set('Authorization', `Bearer ${token}`)
  if (init?.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(path, { ...init, headers })
  const payload: unknown = await response.json()
  if (!response.ok) throw new Error(responseMessage(payload))
  return payload
}

function getRows<T>(payload: unknown, isRow: (value: unknown) => value is T, label: string): T[] {
  if (!isRecord(payload) || !Array.isArray(payload.data) || !payload.data.every(isRow)) {
    throw new Error(`The ${label} response was invalid.`)
  }
  return payload.data
}

function formatCurrency(value: number): string {
  return new Intl.NumberFormat(undefined, {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 2,
  }).format(value)
}

function formatDate(value: string): string {
  return new Date(value.replace(' ', 'T') + (value.includes('Z') ? '' : 'Z')).toLocaleString()
}

function downloadReportPdf(report: AgentReport): void {
  if (!jsPDFModule) throw new Error('PDF support is still loading. Try again in a moment.')
  const { jsPDF } = jsPDFModule
  const pdf = new jsPDF({ unit: 'mm', format: 'a4' })
  const margin = 18
  const contentWidth = pdf.internal.pageSize.getWidth() - margin * 2
  const pageBottom = pdf.internal.pageSize.getHeight() - margin
  let y = margin + 4

  const addWrappedText = (text: string, fontSize: number, style: 'normal' | 'bold' = 'normal'): void => {
    pdf.setFont('helvetica', style)
    pdf.setFontSize(fontSize)
    const lines = pdf.splitTextToSize(text, contentWidth)
    const lineHeight = fontSize * 0.48
    if (y + lines.length * lineHeight > pageBottom) {
      pdf.addPage()
      y = margin
    }
    pdf.text(lines, margin, y)
    y += lines.length * lineHeight + 3
  }

  addWrappedText(report.title, 18, 'bold')
  addWrappedText(`${report.report_type.toUpperCase()} REPORT · ${formatDate(report.created_at)}`, 9)
  addWrappedText('Summary', 12, 'bold')
  addWrappedText(report.content.summary, 10)
  addWrappedText('Metrics', 12, 'bold')

  for (const [label, value] of Object.entries(report.content.metrics)) {
    const readableLabel = label.replaceAll('_', ' ')
    const readableValue = label.includes('revenue') || label.includes('value')
      ? formatCurrency(value)
      : new Intl.NumberFormat().format(value)
    addWrappedText(`${readableLabel}: ${readableValue}`, 10)
  }

  if (report.content.highlights.length > 0) {
    addWrappedText('Highlights', 12, 'bold')
    for (const highlight of report.content.highlights) {
      addWrappedText(`- ${highlight}`, 10)
    }
  }

  addWrappedText('Data note', 12, 'bold')
  addWrappedText(report.content.data_note, 9)
  pdf.save(`${report.report_type}-report-${report.id}.pdf`)
}

function campaignFromApproval(approval: AgentApproval): CampaignDraft | null {
  const value = approval.content
  if (
    typeof value.campaign_name !== 'string' ||
    typeof value.product_sku !== 'string' ||
    typeof value.audience !== 'string' ||
    typeof value.caption !== 'string' ||
    typeof value.call_to_action !== 'string' ||
    typeof value.data_note !== 'string'
  ) return null
  return {
    campaign_name: value.campaign_name,
    product_sku: value.product_sku,
    audience: value.audience,
    caption: value.caption,
    call_to_action: value.call_to_action,
    data_note: value.data_note,
  }
}

export default function WorkspaceModules({
  view,
  token,
  products,
  salesSummary,
  campaign,
  agentBusy,
  agentError,
  agentAnalysis,
  testSaleId,
  onWorkspaceOperation,
  onRunInventoryAnalysis,
  onRunMarketing,
}: WorkspaceModulesProps) {
  const [customers, setCustomers] = useState<Customer[]>([])
  const [messages, setMessages] = useState<InboxMessage[]>([])
  const [tasks, setTasks] = useState<AgentTask[]>([])
  const [approvals, setApprovals] = useState<AgentApproval[]>([])
  const [reports, setReports] = useState<AgentReport[]>([])
  const [customerForm, setCustomerForm] = useState(EMPTY_CUSTOMER)
  const [inboxForm, setInboxForm] = useState(EMPTY_INBOX_MESSAGE)
  const [moduleError, setModuleError] = useState('')
  const [moduleNotice, setModuleNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [pdfReady, setPdfReady] = useState(false)

  const loadWorkspaceData = useCallback(async () => {
    const [customerPayload, inboxPayload, taskPayload, approvalPayload, reportPayload] = await Promise.all([
      requestJson('/api/customers', token),
      requestJson('/api/inbox', token),
      requestJson('/api/tasks', token),
      requestJson('/api/approvals', token),
      requestJson('/api/reports', token),
    ])
    setCustomers(getRows(customerPayload, isCustomer, 'customers'))
    setMessages(getRows(inboxPayload, isInboxMessage, 'inbox'))
    setTasks(getRows(taskPayload, isAgentTask, 'tasks'))
    setApprovals(getRows(approvalPayload, isAgentApproval, 'approvals'))
    setReports(getRows(reportPayload, isAgentReport, 'reports'))
  }, [token])

  const handleLoadError = useCallback((error: unknown) => {
    setModuleError(error instanceof Error ? error.message : 'Could not load this module.')
  }, [])

  useEffect(() => {
    let active = true
    void loadWorkspaceData().catch((error: unknown) => {
      if (active) handleLoadError(error)
    })
    return () => { active = false }
  }, [handleLoadError, loadWorkspaceData])

  useEffect(() => {
    if (view !== 'Reports' || (pdfReady && jsPDFModule !== null)) return
    let active = true
    void import('jspdf').then((module) => {
      jsPDFModule = module
      if (active) setPdfReady(true)
    }).catch((error: unknown) => {
      if (active) setModuleError(error instanceof Error ? `Could not load PDF support: ${error.message}` : 'Could not load PDF support.')
    })
    return () => { active = false }
  }, [pdfReady, view])

  async function refreshModuleData(message?: string): Promise<void> {
    setModuleError('')
    await loadWorkspaceData()
    if (message) setModuleNotice(message)
  }

  function handleDownloadReport(report: AgentReport): void {
    setModuleError('')
    try {
      downloadReportPdf(report)
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not create the report PDF.')
    }
  }

  const canDownloadReportPdf = pdfReady && jsPDFModule !== null

  async function handleSaveCustomer(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    try {
      await requestJson('/api/customers', token, {
        method: 'POST',
        body: JSON.stringify({
          ...customerForm,
          email: customerForm.email || null,
          phone: customerForm.phone || null,
          notes: customerForm.notes || null,
        }),
      })
      setCustomerForm(EMPTY_CUSTOMER)
      await refreshModuleData('Customer saved in the local workspace.')
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not save customer.')
    } finally {
      setBusy(false)
    }
  }

  async function handleSaveInboxMessage(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    try {
      await requestJson('/api/inbox', token, {
        method: 'POST',
        body: JSON.stringify({
          ...inboxForm,
          customer_id: inboxForm.customer_id ? Number(inboxForm.customer_id) : null,
        }),
      })
      setInboxForm(EMPTY_INBOX_MESSAGE)
      await refreshModuleData('Local inbox message saved. No external inbox was contacted.')
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not save inbox message.')
    } finally {
      setBusy(false)
    }
  }

  async function draftReply(messageId: number): Promise<void> {
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    try {
      const payload = await requestJson(`/api/inbox/${messageId}/draft-reply`, token, { method: 'POST' })
      const notice = isRecord(payload) && typeof payload.message === 'string'
        ? payload.message
        : 'Reply draft prepared for owner review.'
      await refreshModuleData(notice)
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not draft a reply.')
    } finally {
      setBusy(false)
    }
  }

  async function generateTasks(): Promise<void> {
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    const operation = (async () => {
      const payload = await requestJson('/api/agents/tasks/generate', token, {
        method: 'POST',
        body: JSON.stringify(testSaleId === null ? {} : { test_sale_id: testSaleId }),
      })
      const notice = isRecord(payload) && typeof payload.message === 'string'
        ? `${payload.message} ${String(payload.created_count ?? 0)} new task(s).`
        : 'Internal tasks generated from saved records.'
      await refreshModuleData(notice)
    })()
    onWorkspaceOperation('tasks', operation)
    try {
      await operation
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not generate tasks.')
    } finally {
      setBusy(false)
    }
  }

  async function setTaskStatus(task: AgentTask, status: 'open' | 'done'): Promise<void> {
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    try {
      await requestJson(`/api/tasks/${task.id}`, token, {
        method: 'PATCH',
        body: JSON.stringify({ status }),
      })
      await refreshModuleData(status === 'done' ? 'Task marked complete.' : 'Task reopened.')
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not update task.')
    } finally {
      setBusy(false)
    }
  }

  async function decideApproval(approval: AgentApproval, decision: 'approved' | 'rejected'): Promise<void> {
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    try {
      const payload = await requestJson(`/api/approvals/${approval.id}/decision`, token, {
        method: 'POST',
        body: JSON.stringify({ decision }),
      })
      const notice = isRecord(payload) && typeof payload.message === 'string'
        ? payload.message
        : 'Approval decision saved.'
      await refreshModuleData(notice)
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not save approval decision.')
    } finally {
      setBusy(false)
    }
  }

  async function generateReport(reportType: AgentReport['report_type']): Promise<void> {
    setBusy(true)
    setModuleError('')
    setModuleNotice('')
    const operation = (async () => {
      const payload = await requestJson('/api/agents/reports', token, {
        method: 'POST',
        body: JSON.stringify({ report_type: reportType }),
      })
      const notice = isRecord(payload) && typeof payload.message === 'string'
        ? payload.message
        : 'Report generated from saved local records.'
      await refreshModuleData(notice)
    })()
    onWorkspaceOperation('report', operation)
    try {
      await operation
    } catch (error) {
      setModuleError(error instanceof Error ? error.message : 'Could not generate report.')
    } finally {
      setBusy(false)
    }
  }

  const lowStockProducts = products.filter((product) => product.stock <= product.low_stock_threshold)
  const inStockUnits = products.reduce((sum, product) => sum + product.stock, 0)
  const inventoryCostValue = products.reduce((sum, product) => sum + product.cost * product.stock, 0)
  const pendingApprovals = approvals.filter((approval) => approval.status === 'pending')
  const openTasks = tasks.filter((task) => task.status === 'open')
  const latestOverviewReportId = reports.find((report) => report.report_type === 'overview')?.id

  return (
    <div className="workspace-module">
      <section className="welcome-row">
        <div>
          <p className="eyebrow">LOCAL WORKSPACE · AGENT ASSISTED</p>
          <h1>{view}</h1>
          <p className="welcome-copy">
            Agents read saved local data and create internal drafts. They do not edit business records or send messages.
          </p>
        </div>
      </section>

      {moduleError && <div className="notice error-notice" role="alert">{moduleError}</div>}
      {moduleNotice && <div className="notice success-notice" role="status">{moduleNotice}</div>}
      {view === 'Inventory' && (
        <>
          <section className="metric-grid module-metrics">
            <article className="metric-card"><div className="metric-heading"><span>Catalog products</span></div><div className="metric-value">{products.length}</div><p>Saved records only</p></article>
            <article className="metric-card"><div className="metric-heading"><span>Low or out of stock</span></div><div className="metric-value">{lowStockProducts.length}</div><p>At or below each saved threshold</p></article>
            <article className="metric-card"><div className="metric-heading"><span>Units in stock</span></div><div className="metric-value">{inStockUnits}</div><p>Across saved products</p></article>
            <article className="metric-card"><div className="metric-heading"><span>Estimated cost value</span></div><div className="metric-value">{formatCurrency(inventoryCostValue)}</div><p>Unit cost × saved stock</p></article>
          </section>
          <section className="module-panel">
            <div className="module-panel-heading"><div><p className="eyebrow">INVENTORY AGENT</p><h2>Tasks and reports</h2><p>Stock tasks are rule-based drafts; no orders or product changes are made.</p></div></div>
            <div className="module-actions">
              <button className="primary-button" disabled={busy} onClick={() => void generateTasks()} type="button">{busy ? 'Working…' : 'Generate stock tasks'}</button>
              <button className="secondary-button" disabled={busy} onClick={() => void generateReport('inventory')} type="button">Build inventory report</button>
              <button className="secondary-button" disabled={agentBusy || products.length === 0} onClick={onRunInventoryAnalysis} type="button">{agentBusy ? 'Agent working…' : 'Analyze with Gemini'}</button>
            </div>
            {agentAnalysis && <p className="module-agent-result">{agentAnalysis}</p>}
            {agentError && <p className="notice error-notice" role="alert">{agentError}</p>}
          </section>
          <section className="products-panel">
            <div className="panel-title-row"><div><p className="eyebrow">SAVED STOCK</p><h2>Inventory levels</h2></div><span className="panel-count">{products.length} items</span></div>
            {products.length === 0 ? <div className="empty-state"><h2>No saved products</h2><p>Add products first; inventory reports use saved catalog data only.</p></div> : (
              <div className="product-table-wrap"><table className="product-table">
                <thead><tr><th>Product</th><th>SKU</th><th>On hand</th><th>Threshold</th><th>Status</th></tr></thead>
                <tbody>{products.map((product) => <tr key={product.id}>
                  <td><strong>{product.name}</strong><span className="product-category">{product.category || 'Uncategorized'}</span></td>
                  <td className="sku-cell">{product.sku}{product.is_demo && <span className="test-badge">TEST</span>}</td>
                  <td>{product.stock}</td><td>{product.low_stock_threshold}</td>
                  <td><span className={`stock-badge ${product.stock_status}`}>{product.stock_status.replace('_', ' ')}</span></td>
                </tr>)}</tbody>
              </table></div>
            )}
          </section>
        </>
      )}

      {view === 'Customers' && (
        <>
          <section className="module-panel">
            <div className="module-panel-heading"><div><p className="eyebrow">LOCAL CUSTOMER RECORD</p><h2>Add customer</h2><p>Stored in this local SQLite workspace; no messages are sent.</p></div></div>
            <form className="module-form" onSubmit={(event) => void handleSaveCustomer(event)}>
              <label>Name<input maxLength={255} onChange={(event) => setCustomerForm({ ...customerForm, name: event.target.value })} required value={customerForm.name} /></label>
              <label>Email<input maxLength={255} onChange={(event) => setCustomerForm({ ...customerForm, email: event.target.value })} type="email" value={customerForm.email} /></label>
              <label>Phone<input maxLength={40} onChange={(event) => setCustomerForm({ ...customerForm, phone: event.target.value })} value={customerForm.phone} /></label>
              <label>Notes<input maxLength={2000} onChange={(event) => setCustomerForm({ ...customerForm, notes: event.target.value })} value={customerForm.notes} /></label>
              <button className="primary-button" disabled={busy} type="submit">{busy ? 'Saving…' : 'Save customer'}</button>
            </form>
          </section>
          <section className="products-panel">
            <div className="panel-title-row"><div><p className="eyebrow">SAVED LOCALLY</p><h2>Customers</h2></div><span className="panel-count">{customers.length} records</span></div>
            {customers.length === 0 ? <div className="empty-state"><h2>No customer records yet</h2><p>Customer records appear here after you add them. Agents do not invent customer details.</p></div> : (
              <div className="product-table-wrap"><table className="product-table">
                <thead><tr><th>Name</th><th>Email</th><th>Phone</th><th>Notes</th></tr></thead>
                <tbody>{customers.map((customer) => <tr key={customer.id}><td><strong>{customer.name}</strong></td><td>{customer.email || '—'}</td><td>{customer.phone || '—'}</td><td>{customer.notes || '—'}</td></tr>)}</tbody>
              </table></div>
            )}
          </section>
        </>
      )}

      {view === 'Marketing' && (
        <>
          <section className="module-panel">
            <div className="module-panel-heading"><div><p className="eyebrow">MARKETING MANAGER</p><h2>Campaign drafts</h2><p>Drafts use saved products and sales. Nothing is published or sent.</p></div></div>
            <div className="module-actions"><button className="primary-button" disabled={agentBusy || products.every((product) => product.stock <= 0)} onClick={onRunMarketing} type="button">{agentBusy ? 'Agent working…' : 'Draft campaign for review'}</button></div>
            {agentError && <p className="notice error-notice" role="alert">{agentError}</p>}
            {agentAnalysis && <p className="module-agent-result">{agentAnalysis}</p>}
          </section>
          {campaign ? <CampaignCard campaign={campaign} /> : (
            <section className="products-panel empty-state"><h2>No campaign draft in this session</h2><p>Draft a campaign to review it here. Saved campaign drafts also appear in Approvals.</p></section>
          )}
        </>
      )}

      {view === 'Inbox' && (
        <>
          <section className="module-panel">
            <div className="module-panel-heading"><div><p className="eyebrow">LOCAL INBOX</p><h2>Add a message for review</h2><p>Paste a message manually. This does not connect to or send anything through an external service.</p></div></div>
            <form className="module-form" onSubmit={(event) => void handleSaveInboxMessage(event)}>
              <label>Customer<select onChange={(event) => setInboxForm({ ...inboxForm, customer_id: event.target.value })} value={inboxForm.customer_id}><option value="">Not linked</option>{customers.map((customer) => <option key={customer.id} value={customer.id}>{customer.name}</option>)}</select></label>
              <label>Sender<input maxLength={255} onChange={(event) => setInboxForm({ ...inboxForm, sender: event.target.value })} required value={inboxForm.sender} /></label>
              <label>Subject<input maxLength={255} onChange={(event) => setInboxForm({ ...inboxForm, subject: event.target.value })} required value={inboxForm.subject} /></label>
              <label className="module-form-wide">Message<textarea maxLength={5000} onChange={(event) => setInboxForm({ ...inboxForm, message: event.target.value })} required rows={3} value={inboxForm.message} /></label>
              <button className="primary-button" disabled={busy} type="submit">{busy ? 'Saving…' : 'Save local message'}</button>
            </form>
          </section>
          <section className="module-list">
            <div className="panel-title-row"><div><p className="eyebrow">MESSAGES AND REPLY DRAFTS</p><h2>Inbox queue</h2></div><span className="panel-count">{messages.length} messages</span></div>
            {messages.length === 0 ? <div className="empty-state"><h2>Inbox is empty</h2><p>Add a local message above; no external inbox is connected.</p></div> : messages.map((message) => (
              <article className="module-item" key={message.id}>
                <div className="module-item-heading"><div><strong>{message.subject}</strong><span>{message.sender} · {formatDate(message.created_at)}</span></div><span className={`stock-badge ${message.status === 'open' ? 'low_stock' : message.status === 'approved' ? 'in_stock' : 'out_of_stock'}`}>{message.status}</span></div>
                <p>{message.message}</p>
                {message.reply_draft && <div className="draft-box"><strong>Reply draft · not sent</strong><p>{message.reply_draft}</p></div>}
                {message.status === 'open' && <button className="secondary-button" disabled={busy} onClick={() => void draftReply(message.id)} type="button">Draft reply for approval</button>}
              </article>
            ))}
          </section>
        </>
      )}

      {view === 'Approvals' && (
        <section className="module-list">
          <div className="panel-title-row"><div><p className="eyebrow">OWNER REVIEW</p><h2>Approval queue</h2></div><span className="panel-count">{pendingApprovals.length} pending</span></div>
          <p className="module-note">Approval only changes the local draft status; it never sends a reply or publishes a campaign.</p>
          {approvals.length === 0 ? <div className="empty-state"><h2>No drafts waiting</h2><p>Marketing campaign drafts and local inbox reply drafts appear here for review.</p></div> : approvals.map((approval) => (
            <article className="module-item" key={approval.id}>
              <div className="module-item-heading"><div><strong>{approval.title}</strong><span>{approval.kind === 'inbox_reply' ? 'Inbox reply draft' : 'Marketing campaign draft'} · {formatDate(approval.created_at)}</span></div><span className={`stock-badge ${approval.status === 'pending' ? 'low_stock' : approval.status === 'approved' ? 'in_stock' : 'out_of_stock'}`}>{approval.status}</span></div>
              {approval.kind === 'inbox_reply' ? <p>{String(approval.content.reply ?? '')}</p> : (
                <CampaignCard campaign={campaignFromApproval(approval)} />
              )}
              {approval.status === 'pending' && <div className="module-actions"><button className="primary-button" disabled={busy} onClick={() => void decideApproval(approval, 'approved')} type="button">Approve draft</button><button className="secondary-button" disabled={busy} onClick={() => void decideApproval(approval, 'rejected')} type="button">Reject draft</button></div>}
            </article>
          ))}
        </section>
      )}

      {view === 'Reports' && (
        <>
          <section className="module-panel">
            <div className="module-panel-heading"><div><p className="eyebrow">BUSINESS ANALYST</p><h2>Saved-data reports</h2><p>Local rule-based reports; TEST sales are separated from real sales. Current 30-day real sales: {salesSummary.sales_count} · {formatCurrency(salesSummary.revenue)}.</p></div></div>
            <div className="module-actions">
              <button className="primary-button" data-agent-target="generate-overview-report" disabled={busy} onClick={() => void generateReport('overview')} type="button">Build overview report</button>
              <button className="secondary-button" disabled={busy} onClick={() => void generateReport('inventory')} type="button">Build inventory report</button>
              <button className="secondary-button" disabled={busy} onClick={() => void generateReport('sales')} type="button">Build sales report</button>
            </div>
          </section>
          {reports.length === 0 ? <section className="products-panel empty-state"><h2>No reports saved</h2><p>Generate a report to save a snapshot of current local business records.</p></section> : reports.map((report) => (
            <article className="module-item" key={report.id}>
              <div className="module-item-heading"><div><strong>{report.title}</strong><span>{formatDate(report.created_at)}</span></div><span className="panel-count">{report.report_type}</span></div>
              <p>{report.content.summary}</p>
              <div className="report-metrics">{Object.entries(report.content.metrics).map(([label, value]) => <div key={label}><span>{label.replaceAll('_', ' ')}</span><strong>{label.includes('revenue') || label.includes('value') ? formatCurrency(value) : value}</strong></div>)}</div>
              {report.content.highlights.map((highlight) => <p className="module-note" key={highlight}>{highlight}</p>)}
              <small className="module-note">{report.content.data_note}</small>
              <div className="module-actions"><button className="secondary-button" data-agent-target={report.id === latestOverviewReportId ? 'download-overview-report' : undefined} disabled={!canDownloadReportPdf} onClick={() => handleDownloadReport(report)} type="button">{canDownloadReportPdf ? 'Download PDF' : 'Preparing PDF…'}</button></div>
            </article>
          ))}
        </>
      )}

      {view === 'Tasks' && (
        <section className="module-list">
          <div className="panel-title-row"><div><p className="eyebrow">OPERATIONS COORDINATOR</p><h2>Internal task drafts</h2></div><span className="panel-count">{openTasks.length} open</span></div>
          <p className="module-note">Tasks are suggested from saved low-stock products and local inbox messages. No purchases or business-record changes are made.</p>
          <div className="module-actions"><button className="primary-button" data-agent-target="generate-tasks" disabled={busy} onClick={() => void generateTasks()} type="button">{busy ? 'Generating…' : 'Generate tasks from saved data'}</button></div>
          {tasks.length === 0 ? <div className="empty-state"><h2>No tasks yet</h2><p>Run the Operations Coordinator to find stock and inbox follow-ups.</p></div> : tasks.map((task) => (
            <article className={`module-item${task.status === 'done' ? ' completed' : ''}`} key={task.id}>
              <div className="module-item-heading"><div><strong>{task.title}</strong><span>{task.source_agent.replaceAll('_', ' ')} · {formatDate(task.created_at)}</span></div><span className={`stock-badge ${task.status === 'done' ? 'in_stock' : 'low_stock'}`}>{task.status}</span></div>
              <p>{task.description}</p>
              <button className="secondary-button" disabled={busy} onClick={() => void setTaskStatus(task, task.status === 'done' ? 'open' : 'done')} type="button">{task.status === 'done' ? 'Reopen task' : 'Mark complete'}</button>
            </article>
          ))}
        </section>
      )}
    </div>
  )
}

function CampaignCard({ campaign }: { campaign: CampaignDraft | null }) {
  if (!campaign) return <p className="module-note">Campaign data is not available in this record.</p>
  return (
    <article className="module-item campaign-card">
      <div className="module-item-heading"><div><strong>{campaign.campaign_name}</strong><span>{campaign.product_sku} · {campaign.audience}</span></div><span className="test-badge">DRAFT</span></div>
      <p>{campaign.caption}</p>
      <p><strong>Call to action:</strong> {campaign.call_to_action}</p>
      <small className="module-note">{campaign.data_note}</small>
    </article>
  )
}
