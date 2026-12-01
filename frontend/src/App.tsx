import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import WorkspaceModules, {
  type WorkspaceModuleView,
  type WorkspaceOperationKind,
} from './WorkspaceModules'
import './App.css'

const DEMO_TOKEN_KEY = 'ledgerly_demo_token'
const AUTO_PRODUCT_INTERVAL_MS = 60 * 1000
const MAX_AUTO_PRODUCTS = 10
const workspaceModuleViews: WorkspaceModuleView[] = [
  'Inventory',
  'Customers',
  'Marketing',
  'Inbox',
  'Approvals',
  'Reports',
  'Tasks',
]

function isWorkspaceModuleView(view: string): view is WorkspaceModuleView {
  return workspaceModuleViews.some((moduleView) => moduleView === view)
}

type ApiStatus = 'checking' | 'online' | 'offline'
type StockStatus = 'in_stock' | 'low_stock' | 'out_of_stock'

type UserProfile = {
  id: number
  name: string
  email: string
}

function isSale(value: unknown): value is Sale {
  if (!isRecord(value) || !Array.isArray(value.items)) return false

  return (
    typeof value.id === 'number' &&
    typeof value.receipt_number === 'string' &&
    typeof value.payment_method === 'string' &&
    typeof value.subtotal === 'number' &&
    typeof value.total === 'number' &&
    typeof value.is_demo === 'boolean' &&
    typeof value.sold_at === 'string' &&
    value.items.every((item) =>
      isRecord(item) &&
      typeof item.product_id === 'number' &&
      typeof item.name === 'string' &&
      typeof item.sku === 'string' &&
      typeof item.quantity === 'number' &&
      typeof item.unit_price === 'number' &&
      typeof item.line_total === 'number',
    )
  )
}

function isSalesSummary(value: unknown): value is SalesSummary {
  return (
    isRecord(value) &&
    typeof value.period_days === 'number' &&
    typeof value.sales_count === 'number' &&
    typeof value.revenue === 'number' &&
    typeof value.units_sold === 'number'
  )
}

function isCampaignDraft(value: unknown): value is CampaignDraft {
  return (
    isRecord(value) &&
    typeof value.campaign_name === 'string' &&
    typeof value.product_sku === 'string' &&
    typeof value.audience === 'string' &&
    typeof value.caption === 'string' &&
    typeof value.call_to_action === 'string' &&
    typeof value.data_note === 'string'
  )
}

function isFormSecurityReport(value: unknown): value is FormSecurityReport {
  return (
    isRecord(value) &&
    typeof value.run_id === 'number' &&
    value.agent === 'form_security_tester' &&
    (value.status === 'succeeded' || value.status === 'failed') &&
    typeof value.summary === 'string' &&
    Array.isArray(value.checks) &&
    value.checks.every((check) =>
      isRecord(check) &&
      typeof check.name === 'string' &&
      typeof check.passed === 'boolean' &&
      typeof check.details === 'string',
    )
  )
}

function isCMSQAReport(value: unknown): value is CMSQAReport {
  return (
    isRecord(value) &&
    typeof value.run_id === 'number' &&
    typeof value.report_id === 'number' &&
    value.agent === 'cms_qa_agent' &&
    (value.status === 'succeeded' || value.status === 'failed') &&
    typeof value.summary === 'string' &&
    Array.isArray(value.checks) &&
    value.checks.every((check) =>
      isRecord(check) &&
      typeof check.module === 'string' &&
      typeof check.name === 'string' &&
      ['passed', 'failed', 'skipped'].includes(String(check.status)) &&
      typeof check.details === 'string',
    )
  )
}

type Product = {
  id: number
  sku: string
  name: string
  category: string | null
  description: string | null
  price: number
  cost: number
  stock: number
  low_stock_threshold: number
  stock_status: StockStatus
  is_demo: boolean
  created_at: string
}

type ProductForm = {
  sku: string
  name: string
  category: string
  description: string
  price: string
  cost: string
  stock: string
  low_stock_threshold: string
  is_demo: boolean
}

type ProductTextField = Exclude<keyof ProductForm, 'is_demo'>

type ProductDraft = {
  sku: string
  name: string
  category: string
  description: string
  price: number
  cost: number
  stock: number
  low_stock_threshold: number
  is_demo: boolean
}

type AgentCursorState = {
  left: number
  top: number
  visible: boolean
  clicking: boolean
  label: string
}

type SaleItem = {
  product_id: number
  name: string
  sku: string
  quantity: number
  unit_price: number
  line_total: number
}

type Sale = {
  id: number
  receipt_number: string
  payment_method: string
  subtotal: number
  total: number
  is_demo: boolean
  sold_at: string
  items: SaleItem[]
}

type TestCycleCheckout = {
  resolve: (sale: Sale) => void
  reject: (error: Error) => void
}

type TestCycleResult = {
  product: Product
  sale: Sale
}

type WorkspaceOperation = {
  kind: WorkspaceOperationKind
  promise: Promise<void>
} | null

type SalesSummary = {
  period_days: number
  sales_count: number
  revenue: number
  units_sold: number
}

type CampaignDraft = {
  campaign_name: string
  product_sku: string
  audience: string
  caption: string
  call_to_action: string
  data_note: string
}

type FormSecurityCheck = {
  name: string
  passed: boolean
  details: string
}

type FormSecurityReport = {
  run_id: number
  agent: 'form_security_tester'
  status: 'succeeded' | 'failed'
  summary: string
  checks: FormSecurityCheck[]
}

type CMSQACheck = {
  module: string
  name: string
  status: 'passed' | 'failed' | 'skipped'
  details: string
}

type CMSQAReport = {
  run_id: number
  report_id: number
  agent: 'cms_qa_agent'
  status: 'succeeded' | 'failed'
  summary: string
  checks: CMSQACheck[]
}

type AgentOwner = 'product_manager' | 'product_reviewer' | 'sales_manager' | 'marketing_manager' | 'operations_coordinator' | 'business_analyst' | 'security_tester' | 'cms_qa_agent'

type AgentAction = 'analysis' | 'creation' | 'sales_analysis' | 'marketing_draft' | 'test_cycle' | 'security_test' | 'cms_qa' | null
type AgentPreviewPhase = 'opening' | 'processing' | 'reviewing' | 'saving' | 'refreshing' | 'complete' | 'failed'
type ProductReviewResult = {
  run_id: number
  review_run_id: number
  approved: boolean
  feedback: string
}

type ApiHealthResult = { online: true } | { online: false; error: string }

const emptyProductForm: ProductForm = {
  sku: '',
  name: '',
  category: '',
  description: '',
  price: '',
  cost: '',
  stock: '0',
  low_stock_threshold: '5',
  is_demo: true,
}

const navigation = [
  { label: 'Overview', symbol: 'OV' },
  { label: 'Products', symbol: 'PR' },
  { label: 'Sales & POS', symbol: 'SA' },
  { label: 'Inventory', symbol: 'IN' },
  { label: 'Customers', symbol: 'CU' },
  { label: 'Marketing', symbol: 'MA' },
  { label: 'Inbox', symbol: 'IB' },
  { label: 'AI agents', symbol: 'AI' },
  { label: 'Approvals', symbol: 'AP' },
  { label: 'Tasks', symbol: 'TK' },
  { label: 'Reports', symbol: 'RE' },
]

const AGENT_CURSOR_LABELS: Record<string, string> = {
  'products-tab': 'Opening Products',
  'sales-tab': 'Opening Sales & POS',
  'tasks-tab': 'Opening Tasks',
  'reports-tab': 'Opening Reports',
  'add-product': 'Clicking Add product',
  'product-name': 'Typing product name',
  'product-sku': 'Typing SKU',
  'product-category': 'Typing category',
  'product-price': 'Typing price',
  'product-cost': 'Typing unit cost',
  'product-stock': 'Typing stock quantity',
  'product-threshold': 'Typing low-stock threshold',
  'product-description': 'Typing description',
  'save-product': 'Clicking Save product',
  'test-sale-product': 'Selecting the TEST product',
  'test-sale-quantity': 'Entering TEST sale quantity',
  'test-sale-payment': 'Selecting TEST payment method',
  'test-sale-submit': 'Saving TEST POS sale',
  'generate-tasks': 'Creating internal TEST follow-up task',
  'generate-overview-report': 'Generating saved-data report',
  'download-overview-report': 'Downloading overview report PDF',
  'run-form-security-check': 'Checking isolated form SQL safety',
  'run-cms-qa': 'Running the isolated CMS QA suite',
}

const AGENT_REVIEW_CURSOR_LABELS: Record<string, string> = {
  'product-name': 'Reviewer checking product name',
  'product-sku': 'Reviewer checking SKU',
  'product-category': 'Reviewer checking category',
  'product-price': 'Reviewer checking price',
  'product-cost': 'Reviewer checking unit cost',
  'product-stock': 'Reviewer checking stock quantity',
  'product-threshold': 'Reviewer checking low-stock threshold',
  'product-description': 'Reviewer checking description',
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isUserProfile(value: unknown): value is UserProfile {
  return (
    isRecord(value) &&
    typeof value.id === 'number' &&
    typeof value.name === 'string' &&
    typeof value.email === 'string'
  )
}

function readRememberedToken(): string | null {
  try {
    return window.sessionStorage.getItem(DEMO_TOKEN_KEY)
  } catch {
    return null
  }
}

function errorFromResponse(payload: unknown): string {
  if (!isRecord(payload)) return 'The server returned an invalid response.'
  if (typeof payload.message === 'string') return payload.message

  if (isRecord(payload.errors)) {
    const firstError = Object.values(payload.errors).flat()[0]
    if (typeof firstError === 'string') return firstError
  }
  if (typeof payload.detail === 'string') return payload.detail

  return 'The request could not be completed.'
}

function isProduct(value: unknown): value is Product {
  if (!isRecord(value)) return false

  return (
    typeof value.id === 'number' &&
    typeof value.sku === 'string' &&
    typeof value.name === 'string' &&
    (typeof value.category === 'string' || value.category === null) &&
    (typeof value.description === 'string' || value.description === null) &&
    typeof value.price === 'number' &&
    typeof value.cost === 'number' &&
    typeof value.stock === 'number' &&
    typeof value.low_stock_threshold === 'number' &&
    ['in_stock', 'low_stock', 'out_of_stock'].includes(String(value.stock_status)) &&
    typeof value.is_demo === 'boolean' &&
    typeof value.created_at === 'string'
  )
}

function isProductDraft(value: unknown): value is ProductDraft {
  return (
    isRecord(value) &&
    typeof value.sku === 'string' &&
    typeof value.name === 'string' &&
    typeof value.category === 'string' &&
    typeof value.description === 'string' &&
    typeof value.price === 'number' &&
    typeof value.cost === 'number' &&
    typeof value.stock === 'number' &&
    typeof value.low_stock_threshold === 'number' &&
    value.is_demo === true
  )
}

function isProductReviewResult(value: unknown): value is ProductReviewResult {
  return (
    isRecord(value) &&
    typeof value.run_id === 'number' &&
    typeof value.review_run_id === 'number' &&
    typeof value.approved === 'boolean' &&
    typeof value.feedback === 'string'
  )
}

async function requestApiHealth(signal?: AbortSignal): Promise<ApiHealthResult> {
  try {
    const response = await fetch('/api/health', { signal })
    if (!response.ok) throw new Error(`Backend returned HTTP ${response.status}`)

    const health: unknown = await response.json()
    if (!isRecord(health) || health.status !== 'ok') {
      throw new Error('Backend health response was unexpected')
    }

    return { online: true }
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      return { online: false, error: 'Request cancelled' }
    }

    return {
      online: false,
      error: error instanceof Error ? error.message : 'Unable to reach the backend',
    }
  }
}

function formatCurrency(value: number): string {
  return new Intl.NumberFormat(undefined, {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 2,
  }).format(value)
}

function App() {
  const [apiStatus, setApiStatus] = useState<ApiStatus>('checking')
  const [apiError, setApiError] = useState('')
  const [token, setToken] = useState<string | null>(readRememberedToken)
  const [user, setUser] = useState<UserProfile | null>(null)
  const [authRestoring, setAuthRestoring] = useState(true)
  const [autoLoginEnabled, setAutoLoginEnabled] = useState(true)
  const [email, setEmail] = useState('owner@ledgerly.test')
  const [password, setPassword] = useState('')
  const [loginError, setLoginError] = useState('')
  const [busy, setBusy] = useState(false)
  const [view, setView] = useState('Overview')
  const [products, setProducts] = useState<Product[]>([])
  const [automaticProductCount, setAutomaticProductCount] = useState<number | null>(null)
  const [autoDemoError, setAutoDemoError] = useState('')
  const [sales, setSales] = useState<Sale[]>([])
  const [testCycleSaleId, setTestCycleSaleId] = useState<number | null>(null)
  const [testCycleResult, setTestCycleResult] = useState<TestCycleResult | null>(null)
  const [salesSummary, setSalesSummary] = useState<SalesSummary>({
    period_days: 30,
    sales_count: 0,
    revenue: 0,
    units_sold: 0,
  })
  const [salesError, setSalesError] = useState('')
  const [saleProductId, setSaleProductId] = useState('')
  const [saleQuantity, setSaleQuantity] = useState('1')
  const [paymentMethod, setPaymentMethod] = useState('cash')
  const [checkoutBusy, setCheckoutBusy] = useState(false)
  const [productsError, setProductsError] = useState('')
  const [showProductForm, setShowProductForm] = useState(false)
  const [productForm, setProductForm] = useState<ProductForm>(emptyProductForm)
  const [agentAnalysis, setAgentAnalysis] = useState('')
  const [agentError, setAgentError] = useState('')
  const [agentCampaign, setAgentCampaign] = useState<CampaignDraft | null>(null)
  const [formSecurityReport, setFormSecurityReport] = useState<FormSecurityReport | null>(null)
  const [cmsQAReport, setCmsQAReport] = useState<CMSQAReport | null>(null)
  const [agentCreatedProduct, setAgentCreatedProduct] = useState<Product | null>(null)
  const [agentRunId, setAgentRunId] = useState<number | null>(null)
  const [agentDraftRunId, setAgentDraftRunId] = useState<number | null>(null)
  const [agentFormReady, setAgentFormReady] = useState(false)
  const [agentBusy, setAgentBusy] = useState(false)
  const [agentAction, setAgentAction] = useState<AgentAction>(null)
  const [agentLastAction, setAgentLastAction] = useState<AgentAction>(null)
  const [agentOwner, setAgentOwner] = useState<AgentOwner | null>(null)
  const [agentPreviewPhase, setAgentPreviewPhase] = useState<AgentPreviewPhase>('complete')
  const [agentCursor, setAgentCursor] = useState<AgentCursorState>({
    left: 0,
    top: 0,
    visible: false,
    clicking: false,
    label: '',
  })
  const agentCursorElementRef = useRef<HTMLDivElement | null>(null)
  const agentCursorVisibleRef = useRef(false)
  const [autoDemoEnabled, setAutoDemoEnabled] = useState(true)
  const agentBusyRef = useRef(false)
  const agentSaveInFlightRef = useRef(false)
  const agentSavePromiseRef = useRef<Promise<void> | null>(null)
  const agentCreatedProductRef = useRef<Product | null>(null)
  const testCycleCheckoutRef = useRef<TestCycleCheckout | null>(null)
  const workspaceOperationRef = useRef<WorkspaceOperation>(null)

  const checkApi = useCallback(async (signal?: AbortSignal) => {
    const result = await requestApiHealth(signal)
    if (signal?.aborted) return
    setApiStatus(result.online ? 'online' : 'offline')
    setApiError(result.online ? '' : result.error)
  }, [])

  const fetchProducts = useCallback(async (accessToken: string): Promise<Product[]> => {
    const response = await fetch('/api/products', {
      headers: { Accept: 'application/json', Authorization: `Bearer ${accessToken}` },
    })
    const payload: unknown = await response.json()
    if (!response.ok) throw new Error(errorFromResponse(payload))
    if (!isRecord(payload) || !Array.isArray(payload.data) || !payload.data.every(isProduct)) {
      throw new Error('The product list response was invalid.')
    }
    return payload.data
  }, [])

  const fetchAutomaticProductCount = useCallback(async (accessToken: string): Promise<number> => {
    const query = new URLSearchParams({ q: 'TEST-AI-AUTO-', demo: 'true' })
    const response = await fetch(`/api/products?${query}`, {
      headers: { Accept: 'application/json', Authorization: `Bearer ${accessToken}` },
    })
    const payload: unknown = await response.json()
    if (
      !response.ok ||
      !isRecord(payload) ||
      !isRecord(payload.meta) ||
      typeof payload.meta.total !== 'number'
    ) {
      throw new Error(errorFromResponse(payload))
    }
    return payload.meta.total
  }, [])

  const fetchSalesSummary = useCallback(async (accessToken: string): Promise<SalesSummary> => {
    const response = await fetch('/api/sales/summary', {
      headers: { Accept: 'application/json', Authorization: `Bearer ${accessToken}` },
    })
    const payload: unknown = await response.json()
    if (!response.ok || !isSalesSummary(payload)) {
      throw new Error(errorFromResponse(payload))
    }
    return payload
  }, [])

  const fetchSales = useCallback(async (accessToken: string): Promise<Sale[]> => {
    const response = await fetch('/api/sales', {
      headers: { Accept: 'application/json', Authorization: `Bearer ${accessToken}` },
    })
    const payload: unknown = await response.json()
    if (!response.ok) throw new Error(errorFromResponse(payload))
    if (!isRecord(payload) || !Array.isArray(payload.data) || !payload.data.every(isSale)) {
      throw new Error('The saved sales response was invalid.')
    }
    return payload.data
  }, [])

  async function waitForAgentCursor(milliseconds: number): Promise<void> {
    await new Promise<void>((resolve) => window.setTimeout(resolve, milliseconds))
  }

  async function waitForAgentButtonReady(targetName: string): Promise<void> {
    for (let attempt = 0; attempt < 120; attempt += 1) {
      const target = document.querySelector<HTMLButtonElement>(`[data-agent-target="${targetName}"]`)
      if (target && !target.disabled) return
      await waitForAgentCursor(50)
    }
    throw new Error(`The Business Analyst could not prepare the ${targetName} button.`)
  }

  async function waitForAgentCursorTransition(): Promise<void> {
    const cursor = agentCursorElementRef.current
    if (!cursor) return

    const duration = Math.max(
      ...window.getComputedStyle(cursor).transitionDuration.split(',').map((value) => {
        const durationValue = Number.parseFloat(value)
        return value.trim().endsWith('ms') ? durationValue : durationValue * 1000
      }),
    )
    if (!duration) return

    await new Promise<void>((resolve) => {
      let timeout = 0
      const finish = () => {
        window.clearTimeout(timeout)
        cursor.removeEventListener('transitionend', onTransitionEnd)
        resolve()
      }
      const onTransitionEnd = (event: TransitionEvent) => {
        if (
          event.target === cursor &&
          (event.propertyName === 'left' || event.propertyName === 'top')
        ) {
          finish()
        }
      }

      cursor.addEventListener('transitionend', onTransitionEnd)
      timeout = window.setTimeout(finish, duration + 100)
    })
  }

  async function moveAgentCursorTo(
    targetName: string,
    click = false,
    labelOverride?: string,
  ): Promise<void> {
    const target = document.querySelector<HTMLElement>(`[data-agent-target="${targetName}"]`)
    if (!target) throw new Error(`The Product Manager could not find the ${targetName} control.`)

    target.scrollIntoView({ behavior: 'auto', block: 'center' })
    const bounds = target.getBoundingClientRect()
    const label = labelOverride ?? AGENT_CURSOR_LABELS[targetName] ?? 'Product Manager working'
    const cursorWasVisible = agentCursorVisibleRef.current
    agentCursorVisibleRef.current = true
    setAgentCursor({
      left: bounds.left + bounds.width / 2,
      top: bounds.top + bounds.height / 2,
      visible: true,
      clicking: false,
      label,
    })
    await waitForAgentCursor(0)
    if (cursorWasVisible) {
      await waitForAgentCursorTransition()
    }

    if (click) {
      setAgentCursor((current) => ({ ...current, clicking: true }))
      await waitForAgentCursor(30)
      target.focus({ preventScroll: true })
      target.click()
      await waitForAgentCursor(50)
      setAgentCursor((current) => ({ ...current, clicking: false }))
    }
  }

  async function typeAgentProductField(
    targetName: string,
    field: ProductTextField,
    value: string,
  ): Promise<void> {
    await moveAgentCursorTo(targetName, true)
    if (field === 'price' || field === 'cost') {
      setProductForm((current) => ({ ...current, [field]: value }))
      await waitForAgentCursor(120)
      return
    }

    for (let characterCount = 1; characterCount <= value.length; characterCount += 1) {
      const typedValue = value.slice(0, characterCount)
      setProductForm((current) => ({ ...current, [field]: typedValue }))
      if (characterCount < value.length) {
        await waitForAgentCursor(12)
      }
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void requestApiHealth(controller.signal).then((result) => {
      if (controller.signal.aborted) return
      setApiStatus(result.online ? 'online' : 'offline')
      setApiError(result.online ? '' : result.error)
    })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!token || user) {
      return
    }

    let active = true

    void fetch('/api/user', {
      headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
    })
      .then(async (response) => {
        const payload: unknown = await response.json()
        if (!response.ok || !isUserProfile(payload)) {
          throw new Error('The remembered session is no longer valid.')
        }
        if (active) setUser(payload)
      })
      .catch(() => {
        if (!active) return
        try {
          window.sessionStorage.removeItem(DEMO_TOKEN_KEY)
        } catch {
          setLoginError('Could not clear the remembered demo session. Sign out after reconnecting.')
        }
        setToken(null)
        setUser(null)
        setLoginError('Your remembered local session expired. Please sign in again.')
      })
      .finally(() => {
        if (active) setAuthRestoring(false)
      })

    return () => {
      active = false
    }
  }, [token, user])

  useEffect(() => {
    if (token || !autoLoginEnabled) return

    let active = true
    void fetch('/api/demo-login', {
      method: 'POST',
      headers: { Accept: 'application/json' },
    })
      .then(async (response) => {
        const payload: unknown = await response.json()
        if (!response.ok) throw new Error(errorFromResponse(payload))
        if (!isRecord(payload) || typeof payload.token !== 'string' || !isUserProfile(payload.user)) {
          throw new Error('The local demo sign-in response was invalid.')
        }
        if (!active) return
        window.sessionStorage.setItem(DEMO_TOKEN_KEY, payload.token)
        setToken(payload.token)
        setUser(payload.user)
        setLoginError('')
      })
      .catch((error: unknown) => {
        if (active) setLoginError(error instanceof Error ? error.message : 'Automatic local sign-in failed.')
      })
      .finally(() => {
        if (active) setAuthRestoring(false)
      })

    return () => {
      active = false
    }
  }, [autoLoginEnabled, token])

  useEffect(() => {
    if (!token) return
    let active = true

    void fetchProducts(token)
      .then((loadedProducts) => {
        if (active) setProducts(loadedProducts)
      })
      .catch((error: unknown) => {
        if (active) {
          setProductsError(error instanceof Error ? error.message : 'Could not load products.')
        }
      })

    return () => {
      active = false
    }
  }, [fetchProducts, token])

  useEffect(() => {
    if (!token) return

    let active = true
    void fetchAutomaticProductCount(token)
      .then((count) => {
        if (!active) return
        setAutomaticProductCount(count)
        setAutoDemoError('')
      })
      .catch((error: unknown) => {
        if (!active) return
        setAutomaticProductCount(null)
        setAutoDemoError(error instanceof Error ? error.message : 'Could not check the automatic TEST limit.')
      })

    return () => {
      active = false
    }
  }, [fetchAutomaticProductCount, products.length, token])

  useEffect(() => {
    if (!token) return
    let active = true

    void fetchSales(token)
      .then((loadedSales) => {
        if (active) setSales(loadedSales)
      })
      .catch((error: unknown) => {
        if (active) setSalesError(error instanceof Error ? error.message : 'Could not load sales.')
      })

    return () => {
      active = false
    }
  }, [fetchSales, token])

  useEffect(() => {
    if (!token) return
    let active = true

    void fetchSalesSummary(token)
      .then((summary) => {
        if (active) setSalesSummary(summary)
      })
      .catch((error: unknown) => {
        if (active) setSalesError(error instanceof Error ? error.message : 'Could not load sales summary.')
      })

    return () => {
      active = false
    }
  }, [fetchSalesSummary, token])

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setAutoLoginEnabled(false)
    setBusy(true)
    setLoginError('')

    try {
      const response = await fetch('/api/login', {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      })
      const payload: unknown = await response.json()
      if (!response.ok) throw new Error(errorFromResponse(payload))
      if (!isRecord(payload) || typeof payload.token !== 'string' || !isUserProfile(payload.user)) {
        throw new Error('The sign-in response was invalid.')
      }

      window.sessionStorage.setItem(DEMO_TOKEN_KEY, payload.token)
      setToken(payload.token)
      setUser(payload.user)
      setAutoDemoEnabled(true)
      setPassword('')
    } catch (error) {
      setLoginError(error instanceof Error ? error.message : 'Sign-in failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleCreateProduct(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (agentDraftRunId !== null) {
      if (agentBusy && !agentFormReady) return
      handleAgentDraftSaveClick()
      return
    }
    if (agentBusy && agentAction === 'creation') return
    if (!token) return
    setBusy(true)
    setProductsError('')

    try {
      const response = await fetch('/api/products', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          ...productForm,
          price: Number(productForm.price),
          cost: Number(productForm.cost || 0),
          stock: Number(productForm.stock),
          low_stock_threshold: Number(productForm.low_stock_threshold),
        }),
      })
      const payload: unknown = await response.json()
      if (!response.ok) throw new Error(errorFromResponse(payload))
      if (!isRecord(payload)) {
        throw new Error('The saved product response was invalid.')
      }
      const savedProduct = payload.data
      if (!isProduct(savedProduct)) throw new Error('The saved product response was invalid.')

      setProducts((current) => [...current, savedProduct].sort((a, b) => a.name.localeCompare(b.name)))
      setProductForm(emptyProductForm)
      setShowProductForm(false)
    } catch (error) {
      setProductsError(error instanceof Error ? error.message : 'Could not save product.')
    } finally {
      setBusy(false)
    }
  }

  async function handleCheckout(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!token || checkoutBusy) {
      const error = new Error('The TEST checkout could not start.')
      testCycleCheckoutRef.current?.reject(error)
      testCycleCheckoutRef.current = null
      return
    }
    const defaultProductId = products.find((product) => product.stock > 0)?.id
    const selectedProductId = Number(saleProductId || defaultProductId || 0)
    if (!selectedProductId) {
      const error = new Error('Add an in-stock product before completing a sale.')
      setSalesError(error.message)
      testCycleCheckoutRef.current?.reject(error)
      testCycleCheckoutRef.current = null
      return
    }
    const selectedProduct = products.find((product) => product.id === selectedProductId)
    if (testCycleCheckoutRef.current && (!selectedProduct || !selectedProduct.is_demo || selectedProduct.stock < 1)) {
      const error = new Error('The test cycle only allows a sale against the saved TEST product.')
      setSalesError(error.message)
      testCycleCheckoutRef.current.reject(error)
      testCycleCheckoutRef.current = null
      return
    }

    setCheckoutBusy(true)
    setSalesError('')

    try {
      const response = await fetch('/api/sales', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          payment_method: paymentMethod,
          items: [{ product_id: selectedProductId, quantity: Number(saleQuantity) }],
        }),
      })
      const payload: unknown = await response.json()
      if (!response.ok) throw new Error(errorFromResponse(payload))
      if (!isRecord(payload) || !isSale(payload.data)) {
        throw new Error('The saved sale response was invalid.')
      }

      const savedSale = payload.data
      setSales((current) => [savedSale, ...current].slice(0, 20))
      setSaleQuantity('1')
      setProducts(await fetchProducts(token))
      setSales(await fetchSales(token))
      setSalesSummary(await fetchSalesSummary(token))
      if (testCycleCheckoutRef.current) {
        testCycleCheckoutRef.current.resolve(savedSale)
        testCycleCheckoutRef.current = null
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Could not complete the sale.'
      setSalesError(message)
      testCycleCheckoutRef.current?.reject(new Error(message))
      testCycleCheckoutRef.current = null
    } finally {
      setCheckoutBusy(false)
    }
  }

  async function runProductAgent() {
    if (!token || products.length === 0 || agentBusyRef.current) return
    agentBusyRef.current = true
    setAgentBusy(true)
    setAgentAction('analysis')
    setAgentLastAction('analysis')
    setAgentOwner('product_manager')
    setAgentPreviewPhase('processing')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)

    try {
      const response = await fetch('/api/agents/product-analysis', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ product_ids: products.map((product) => product.id) }),
      })
      const payload: unknown = await response.json()

      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') {
          setAgentRunId(payload.run_id)
        }
        throw new Error(errorFromResponse(payload))
      }
      if (
        !isRecord(payload) ||
        typeof payload.analysis !== 'string' ||
        typeof payload.run_id !== 'number'
      ) {
        throw new Error('The agent returned an invalid response.')
      }

      setAgentAnalysis(payload.analysis)
      setAgentRunId(payload.run_id)
      setAgentPreviewPhase('refreshing')
      setProducts(await fetchProducts(token))
      setAgentPreviewPhase('complete')
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The agent run failed.')
    } finally {
      agentBusyRef.current = false
      setAgentBusy(false)
      setAgentAction(null)
    }
  }

  async function saveAgentProductDraft(): Promise<void> {
    if (!token || agentDraftRunId === null || agentSaveInFlightRef.current) return
    agentSaveInFlightRef.current = true
    setBusy(true)
    setProductsError('')

    try {
      const response = await fetch(`/api/agents/product-create/${agentDraftRunId}/save`, {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
        },
      })
      const payload: unknown = await response.json()

      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') {
          setAgentRunId(payload.run_id)
        }
        throw new Error(errorFromResponse(payload))
      }
      if (
        !isRecord(payload) ||
        typeof payload.run_id !== 'number' ||
        typeof payload.message !== 'string' ||
        !isProduct(payload.product)
      ) {
        throw new Error('The saved TEST product response was invalid.')
      }

      const savedProduct = payload.product
      setAgentRunId(payload.run_id)
      setAgentAnalysis(payload.message)
      setAgentCreatedProduct(savedProduct)
      agentCreatedProductRef.current = savedProduct
      setAgentPreviewPhase('refreshing')
      const refreshedProducts = await fetchProducts(token)
      const visibleProducts = savedProduct.sku.startsWith('TEST-AI-CYCLE-')
        ? [savedProduct, ...refreshedProducts.filter((product) => product.id !== savedProduct.id)]
          .slice(0, Math.max(refreshedProducts.length, 1))
        : refreshedProducts
      setProducts(visibleProducts)
      setProductForm(emptyProductForm)
      setShowProductForm(false)
      setAgentDraftRunId(null)
      setAgentFormReady(false)
      setAgentPreviewPhase('complete')
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The Product Manager could not save the TEST product.')
      throw error
    } finally {
      agentSaveInFlightRef.current = false
      setBusy(false)
    }
  }

  function handleAgentDraftSaveClick(): void {
    if (agentSaveInFlightRef.current) return
    const savePromise = saveAgentProductDraft()
    agentSavePromiseRef.current = savePromise
    void savePromise.catch(() => undefined)
  }

  const createProductWithAgent = useCallback(async (
    automatic = false,
    testCycle = false,
    orchestrationOwnsLock = false,
  ): Promise<Product | null> => {
    if (!token || (!orchestrationOwnsLock && agentBusyRef.current)) return null
    if (!orchestrationOwnsLock) {
      agentBusyRef.current = true
      setAgentBusy(true)
    }
    setAgentAction('creation')
    setAgentLastAction('creation')
    setAgentOwner('product_manager')
    setAgentPreviewPhase('opening')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    agentCreatedProductRef.current = null
    setAgentRunId(null)
    setAgentDraftRunId(null)
    setAgentFormReady(false)
    agentSaveInFlightRef.current = false
    agentSavePromiseRef.current = null
    setProductForm(emptyProductForm)
    setShowProductForm(false)
    setView('Products')

    let completed = false
    try {
      await waitForAgentCursor(40)
      await moveAgentCursorTo('products-tab', true)
      await moveAgentCursorTo('add-product', true)
      setAgentCursor((current) => ({
        ...current,
        label: automatic || testCycle
          ? 'Preparing local TEST draft'
          : 'Waiting for Gemini product draft',
      }))
      agentCursorVisibleRef.current = false
      setAgentCursor((current) => ({ ...current, visible: false, clicking: false }))
      setAgentPreviewPhase('processing')

      const response = await fetch('/api/agents/product-create', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ automatic, test_cycle: testCycle }),
      })
      const payload: unknown = await response.json()

      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') {
          setAgentRunId(payload.run_id)
        }
        throw new Error(errorFromResponse(payload))
      }
      if (
        !isRecord(payload) ||
        typeof payload.run_id !== 'number' ||
        typeof payload.message !== 'string' ||
        payload.status !== 'drafted' ||
        !isProductDraft(payload.product_draft)
      ) {
        throw new Error('The Product Manager returned an invalid product draft.')
      }

      setAgentRunId(payload.run_id)
      setAgentAnalysis(payload.message)
      setAgentDraftRunId(payload.run_id)
      setProductForm({ ...emptyProductForm })
      const formFields: Array<{ target: string; field: ProductTextField; value: string }> = [
        { target: 'product-name', field: 'name', value: payload.product_draft.name },
        { target: 'product-sku', field: 'sku', value: payload.product_draft.sku },
        { target: 'product-category', field: 'category', value: payload.product_draft.category },
        { target: 'product-price', field: 'price', value: payload.product_draft.price.toFixed(2) },
        { target: 'product-cost', field: 'cost', value: payload.product_draft.cost.toFixed(2) },
        { target: 'product-stock', field: 'stock', value: String(payload.product_draft.stock) },
        {
          target: 'product-threshold',
          field: 'low_stock_threshold',
          value: String(payload.product_draft.low_stock_threshold),
        },
        { target: 'product-description', field: 'description', value: payload.product_draft.description },
      ]
      for (const field of formFields) {
        await typeAgentProductField(field.target, field.field, field.value)
      }
      setAgentFormReady(true)

      setAgentOwner('product_reviewer')
      setAgentPreviewPhase('reviewing')
      setAgentAnalysis('The Product Reviewer is checking every field before the product can be saved.')
      const reviewResponsePromise = fetch(`/api/agents/product-create/${payload.run_id}/review`, {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
        },
      })
      let reviewRequestSettled = false
      void reviewResponsePromise.then(
        () => { reviewRequestSettled = true },
        () => { reviewRequestSettled = true },
      )

      let completedReviewPass = false
      while (!reviewRequestSettled || !completedReviewPass) {
        for (const field of formFields) {
          await moveAgentCursorTo(
            field.target,
            false,
            AGENT_REVIEW_CURSOR_LABELS[field.target],
          )
        }
        completedReviewPass = true
      }

      let reviewResponse: Response
      try {
        reviewResponse = await reviewResponsePromise
      } catch (error) {
        setAgentDraftRunId(null)
        setAgentFormReady(false)
        throw error
      }
      const reviewPayload: unknown = await reviewResponse.json()
      if (!reviewResponse.ok || !isProductReviewResult(reviewPayload)) {
        setAgentDraftRunId(null)
        setAgentFormReady(false)
        throw new Error(errorFromResponse(reviewPayload))
      }
      setAgentRunId(reviewPayload.review_run_id)
      setAgentAnalysis(reviewPayload.feedback)
      if (!reviewPayload.approved) {
        setAgentDraftRunId(null)
        setAgentFormReady(false)
        throw new Error(`Product Reviewer rejected this draft: ${reviewPayload.feedback}`)
      }

      setAgentOwner('product_manager')
      setAgentPreviewPhase('saving')
      await moveAgentCursorTo('save-product', true)

      if (!agentSavePromiseRef.current) {
        throw new Error('The Product Manager did not submit the product form.')
      }
      await agentSavePromiseRef.current
      completed = true
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The agent could not create a product.')
      if (orchestrationOwnsLock) throw error
    } finally {
      if (!orchestrationOwnsLock) {
        agentBusyRef.current = false
        setAgentBusy(false)
        setAgentAction(null)
        agentCursorVisibleRef.current = false
        setAgentCursor((current) => ({ ...current, visible: false, clicking: false }))
      }
    }
    return completed ? agentCreatedProductRef.current : null
  }, [token])

  async function runWorkspaceOperation(kind: WorkspaceOperationKind, targetName: string): Promise<void> {
    workspaceOperationRef.current = null
    await moveAgentCursorTo(targetName, true)
    const operation = readWorkspaceOperation()
    if (!operation || operation.kind !== kind) {
      throw new Error(`The ${kind} agent did not start its requested operation.`)
    }
    await operation.promise
  }

  async function runFullTestCycle(): Promise<void> {
    if (!token || agentBusyRef.current) return
    agentBusyRef.current = true
    setAgentBusy(true)
    setAgentAction('test_cycle')
    setAgentLastAction('test_cycle')
    setAgentOwner('product_manager')
    setAgentPreviewPhase('opening')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)
    setTestCycleSaleId(null)
    setTestCycleResult(null)
    testCycleCheckoutRef.current = null

    try {
      const product = await createProductWithAgent(false, true, true)
      if (!product) {
        throw new Error('The Product Manager and Reviewer did not complete the TEST product.')
      }
      if (!product.is_demo || !product.sku.startsWith('TEST-AI-CYCLE-') || product.stock < 1) {
        throw new Error('The saved TEST product is missing its TEST marker or saleable stock.')
      }

      setAgentAction('test_cycle')
      setAgentOwner('sales_manager')
      setAgentPreviewPhase('opening')
      await moveAgentCursorTo('sales-tab', true)
      await moveAgentCursorTo('test-sale-product')
      setSaleProductId(String(product.id))
      await moveAgentCursorTo('test-sale-quantity')
      setSaleQuantity('1')
      await moveAgentCursorTo('test-sale-payment')
      setPaymentMethod('cash')
      await waitForAgentCursor(50)

      const salePromise = new Promise<Sale>((resolve, reject) => {
        testCycleCheckoutRef.current = { resolve, reject }
      })
      await moveAgentCursorTo('test-sale-submit', true)
      const sale = await salePromise
      if (!sale.is_demo || !sale.items.some((item) => item.product_id === product.id)) {
        throw new Error('The POS sale did not contain the saved TEST product.')
      }
      setTestCycleSaleId(sale.id)
      await waitForAgentCursor(50)

      setAgentOwner('operations_coordinator')
      setAgentPreviewPhase('processing')
      await moveAgentCursorTo('tasks-tab', true)
      await runWorkspaceOperation('tasks', 'generate-tasks')

      setAgentOwner('business_analyst')
      setAgentPreviewPhase('processing')
      await moveAgentCursorTo('reports-tab', true)
      await runWorkspaceOperation('report', 'generate-overview-report')
      await waitForAgentButtonReady('download-overview-report')
      await moveAgentCursorTo('download-overview-report', true)

      setTestCycleResult({ product, sale })
      setAgentPreviewPhase('complete')
      setAgentAnalysis('The TEST product, POS sale, internal task run, and overview report PDF download are complete.')
    } catch (error) {
      const message = error instanceof Error ? error.message : 'The full TEST cycle failed.'
      setAgentPreviewPhase('failed')
      setAgentError(message)
      rejectPendingTestCycleCheckout(new Error(message))
      testCycleCheckoutRef.current = null
    } finally {
      agentBusyRef.current = false
      setAgentBusy(false)
      setAgentAction(null)
      agentCursorVisibleRef.current = false
      setAgentCursor((current) => ({ ...current, visible: false, clicking: false }))
    }
  }

  function readWorkspaceOperation(): WorkspaceOperation {
    return workspaceOperationRef.current
  }

  function rejectPendingTestCycleCheckout(error: Error): void {
    const pendingCheckout = testCycleCheckoutRef.current
    if (pendingCheckout) pendingCheckout.reject(error)
  }

  async function runSalesAgent() {
    if (!token || agentBusyRef.current) return
    agentBusyRef.current = true
    setAgentBusy(true)
    setAgentAction('sales_analysis')
    setAgentLastAction('sales_analysis')
    setAgentOwner('sales_manager')
    setAgentPreviewPhase('processing')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)

    try {
      const response = await fetch('/api/agents/sales-analysis', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
        },
      })
      const payload: unknown = await response.json()

      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') setAgentRunId(payload.run_id)
        throw new Error(errorFromResponse(payload))
      }
      if (!isRecord(payload) || typeof payload.analysis !== 'string' || typeof payload.run_id !== 'number') {
        throw new Error('The Sales Manager returned an invalid response.')
      }

      setAgentAnalysis(payload.analysis)
      setAgentRunId(payload.run_id)
      setAgentPreviewPhase('complete')
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The Sales Manager could not analyze sales.')
    } finally {
      agentBusyRef.current = false
      setAgentBusy(false)
      setAgentAction(null)
    }
  }

  async function runMarketingAgent() {
    if (!token || agentBusyRef.current) return
    agentBusyRef.current = true
    setAgentBusy(true)
    setAgentAction('marketing_draft')
    setAgentLastAction('marketing_draft')
    setAgentOwner('marketing_manager')
    setAgentPreviewPhase('processing')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)

    try {
      const response = await fetch('/api/agents/marketing-draft', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
        },
      })
      const payload: unknown = await response.json()

      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') setAgentRunId(payload.run_id)
        throw new Error(errorFromResponse(payload))
      }
      if (
        !isRecord(payload) ||
        typeof payload.run_id !== 'number' ||
        !isCampaignDraft(payload.campaign) ||
        payload.published !== false
      ) {
        throw new Error('The Marketing Manager returned an invalid campaign response.')
      }

      setAgentCampaign(payload.campaign)
      setAgentRunId(payload.run_id)
      setAgentAnalysis(payload.real_sales_data_available === true
        ? 'Campaign uses saved product and verified non-demo sales data; review before publishing.'
        : payload.demo_sales_data_available === true
          ? 'Only TEST sales were available. This draft uses demo evidence and remains clearly labeled.'
          : 'No verified sales were available. This draft uses product information only.')
      setAgentPreviewPhase('complete')
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The Marketing Manager could not draft a campaign.')
    } finally {
      agentBusyRef.current = false
      setAgentBusy(false)
      setAgentAction(null)
    }
  }

  async function runFormSecurityTester(): Promise<void> {
    if (!token || agentBusyRef.current) return
    agentBusyRef.current = true
    setAgentBusy(true)
    setAgentAction('security_test')
    setAgentLastAction('security_test')
    setAgentOwner('security_tester')
    setAgentPreviewPhase('processing')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)

    try {
      await moveAgentCursorTo('run-form-security-check')
      const response = await fetch('/api/agents/form-security-check', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
        },
      })
      const payload: unknown = await response.json()
      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') {
          setAgentRunId(payload.run_id)
        }
        throw new Error(errorFromResponse(payload))
      }
      if (!isFormSecurityReport(payload)) {
        throw new Error('The Form Security Tester returned an invalid report.')
      }

      setFormSecurityReport(payload)
      setAgentRunId(payload.run_id)
      setAgentAnalysis(payload.summary)
      setAgentPreviewPhase(payload.status === 'succeeded' ? 'complete' : 'failed')
      if (payload.status === 'failed') setAgentError(payload.summary)
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The Form Security Tester could not complete.')
    } finally {
      agentBusyRef.current = false
      setAgentBusy(false)
      setAgentAction(null)
      agentCursorVisibleRef.current = false
      setAgentCursor((current) => ({ ...current, visible: false, clicking: false }))
    }
  }

  async function runCMSQAAgent(): Promise<void> {
    if (!token || agentBusyRef.current) return
    agentBusyRef.current = true
    setAgentBusy(true)
    setAgentAction('cms_qa')
    setAgentLastAction('cms_qa')
    setAgentOwner('cms_qa_agent')
    setAgentPreviewPhase('processing')
    setAgentError('')
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)

    try {
      await moveAgentCursorTo('run-cms-qa')
      const response = await fetch('/api/agents/cms-qa', {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          Authorization: `Bearer ${token}`,
        },
      })
      const payload: unknown = await response.json()
      if (!response.ok) {
        if (isRecord(payload) && typeof payload.run_id === 'number') {
          setAgentRunId(payload.run_id)
        }
        throw new Error(errorFromResponse(payload))
      }
      if (!isCMSQAReport(payload)) {
        throw new Error('The CMS QA Agent returned an invalid report.')
      }

      setCmsQAReport(payload)
      setAgentRunId(payload.run_id)
      setAgentAnalysis(payload.summary)
      setAgentPreviewPhase(payload.status === 'succeeded' ? 'complete' : 'failed')
      if (payload.status === 'failed') setAgentError(payload.summary)
    } catch (error) {
      setAgentPreviewPhase('failed')
      setAgentError(error instanceof Error ? error.message : 'The CMS QA Agent could not complete.')
    } finally {
      agentBusyRef.current = false
      setAgentBusy(false)
      setAgentAction(null)
      agentCursorVisibleRef.current = false
      setAgentCursor((current) => ({ ...current, visible: false, clicking: false }))
    }
  }

  const automaticProductLimitReached = (
    automaticProductCount !== null &&
    automaticProductCount >= MAX_AUTO_PRODUCTS
  )
  const autoScheduleActive = (
    autoDemoEnabled &&
    automaticProductCount !== null &&
    !automaticProductLimitReached
  )

  useEffect(() => {
    if (!token || !user || !autoScheduleActive) return

    let active = true
    let timer = 0
    const scheduleNextProduct = () => {
      timer = window.setTimeout(async () => {
        await createProductWithAgent(true)
        if (active) scheduleNextProduct()
      }, AUTO_PRODUCT_INTERVAL_MS)
    }
    scheduleNextProduct()

    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [autoScheduleActive, createProductWithAgent, token, user])

  function signOut() {
    setAutoLoginEnabled(false)
    if (token) {
      void fetch('/api/logout', {
        method: 'DELETE',
        headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
      })
    }
    try {
      window.sessionStorage.removeItem(DEMO_TOKEN_KEY)
    } catch {
      setLoginError('Could not clear the remembered demo session.')
    }
    setToken(null)
    setUser(null)
    setProducts([])
    setAutomaticProductCount(null)
    setAutoDemoError('')
    setTestCycleSaleId(null)
    setTestCycleResult(null)
    testCycleCheckoutRef.current = null
    workspaceOperationRef.current = null
    setAgentAnalysis('')
    setAgentCampaign(null)
    setAgentCreatedProduct(null)
    setFormSecurityReport(null)
    setCmsQAReport(null)
    setAgentRunId(null)
    setAgentLastAction(null)
    setAgentOwner(null)
    setAgentDraftRunId(null)
    setAgentFormReady(false)
    setAgentPreviewPhase('complete')
    setSales([])
    setSalesSummary({ period_days: 30, sales_count: 0, revenue: 0, units_sold: 0 })
    setAutoDemoEnabled(false)
    setView('Overview')
  }

  if (authRestoring) {
    return (
      <div className="login-page">
        <div className="login-brand">
          <span className="brand-mark">L</span>
          <span><strong>Ledgerly</strong><small>BUSINESS MANAGER</small></span>
        </div>
        <div className="login-card" role="status" aria-live="polite">
          <p className="eyebrow">LOCAL DEMO WORKSPACE</p>
          <h1>Opening your local workspace…</h1>
          <p className="login-intro">Signing in to the local demo and loading the agent dashboard.</p>
        </div>
      </div>
    )
  }

  if (!token || !user) {
    return (
      <div className="login-page">
        <div className="login-brand">
          <span className="brand-mark">L</span>
          <span><strong>Ledgerly</strong><small>BUSINESS MANAGER</small></span>
        </div>
        <form className="login-card" onSubmit={handleLogin}>
          <p className="eyebrow">LOCAL DEMO WORKSPACE</p>
          <h1>Sign in to your business</h1>
          <p className="login-intro">Use the temporary local owner credentials printed by <code>python -m app.seed_demo</code>.</p>
          <label>
            Email address
            <input autoComplete="username" onChange={(event) => setEmail(event.target.value)} required type="email" value={email} />
          </label>
          <label>
            Password
            <input autoComplete="current-password" onChange={(event) => setPassword(event.target.value)} required type="password" value={password} />
          </label>
          {loginError && <p className="form-error" role="alert">{loginError}</p>}
          <button className="primary-button full-width" disabled={busy} type="submit">
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
          <p className="login-safety">The demo account is restricted to local SQLite and is not a production account.</p>
        </form>
        <div className="login-api-status" role="status">
          <span className={`connection-dot ${apiStatus}`} />
          {apiStatus === 'online' ? 'API connected' : apiStatus === 'offline' ? 'API unavailable' : 'Connecting to API'}
          {apiStatus === 'offline' && apiError && <span className="login-api-error">{apiError}</span>}
        </div>
      </div>
    )
  }

  const lowStockCount = products.filter((product) => product.stock_status !== 'in_stock').length
  const demoCount = products.filter((product) => product.is_demo).length
  const agentName = agentOwner === 'product_reviewer'
    ? 'Product Reviewer'
    : agentOwner === 'security_tester'
      ? 'Form Security Tester'
      : agentOwner === 'cms_qa_agent'
        ? 'CMS QA Agent'
    : agentOwner === 'sales_manager'
      ? 'Sales Manager'
      : agentOwner === 'marketing_manager'
        ? 'Marketing Manager'
        : agentOwner === 'operations_coordinator'
          ? 'Operations Coordinator'
          : agentOwner === 'business_analyst'
            ? 'Business Analyst'
            : 'Product Manager'
  const displayedAgentAction = agentAction ?? agentLastAction
  const agentTask = displayedAgentAction === 'cms_qa'
    ? 'Checking Products, POS, Customers, Inbox, Tasks, and Reports in temporary SQLite'
    : displayedAgentAction === 'security_test'
    ? 'Checking Products, POS, Customers, and Inbox handlers in temporary SQLite'
    : displayedAgentAction === 'test_cycle'
    ? agentOwner === 'sales_manager'
      ? 'Recording the TEST transaction through the POS'
      : agentOwner === 'operations_coordinator'
        ? 'Generating internal follow-up tasks'
        : agentOwner === 'business_analyst'
          ? 'Saving the overview report'
          : 'Running the complete local TEST workflow'
    : displayedAgentAction === 'creation' && agentOwner === 'product_reviewer'
    ? 'Reviewing the TEST product draft'
      : displayedAgentAction === 'creation'
      ? 'Drafting and saving a TEST product in the dashboard'
      : displayedAgentAction === 'sales_analysis'
      ? 'Analyzing saved sales'
      : displayedAgentAction === 'marketing_draft'
        ? 'Drafting an owner-review campaign'
          : displayedAgentAction === 'analysis'
            ? 'Analyzing saved inventory'
            : ''
  const agentWorkMessage = displayedAgentAction === 'cms_qa'
    ? 'Running core CMS workflows against a disposable SQLite database. Only the QA audit and report are saved.'
    : displayedAgentAction === 'security_test'
    ? 'Using fixed SQL-shaped text in a disposable local database. No business records or external targets are touched.'
    : displayedAgentAction === 'test_cycle'
    ? agentOwner === 'sales_manager'
      ? 'Saving one TEST sale through the normal POS checkout. TEST stock and revenue remain isolated.'
      : agentOwner === 'operations_coordinator'
        ? 'Turning saved TEST sale data into internal follow-up tasks.'
        : agentOwner === 'business_analyst'
          ? 'Creating a saved overview report from local records.'
          : 'Creating and reviewing one TEST product before continuing through the CMS.'
    : displayedAgentAction === 'creation' && agentOwner === 'product_reviewer'
    ? 'The Product Reviewer is checking each form field. The Product Manager will save it only after approval.'
      : displayedAgentAction === 'creation'
      ? 'The Product Manager is preparing a TEST draft. The Product Reviewer must approve it before it is saved.'
      : displayedAgentAction === 'sales_analysis'
      ? 'Reviewing saved transactions. TEST sales are identified separately; no sales or refunds will be changed.'
      : displayedAgentAction === 'marketing_draft'
        ? 'Preparing campaign copy from saved products and sales. Nothing is published or sent.'
          : displayedAgentAction === 'analysis'
            ? 'Reading current stock and saved thresholds. No product changes will be made.'
            : ''
  const previewAgentAction = displayedAgentAction
    ?? (agentCreatedProduct
      ? 'creation'
      : agentCampaign
        ? 'marketing_draft'
        : agentOwner === 'sales_manager'
          ? 'sales_analysis'
          : agentOwner === 'product_manager'
            ? 'analysis'
            : null)
  const agentPreviewTask = previewAgentAction === 'creation' && agentOwner === 'product_reviewer'
    ? 'Product Reviewer independently checks the draft before approval.'
    : previewAgentAction === 'cms_qa' || previewAgentAction === 'security_test'
      ? agentTask
    : previewAgentAction === 'test_cycle'
      ? agentTask
    : previewAgentAction === 'creation'
      ? 'Product Manager drafts; Product Reviewer approves before saving.'
    : previewAgentAction === 'analysis'
      ? 'Product Manager analyzes saved products and stock levels.'
      : previewAgentAction === 'sales_analysis'
        ? 'Sales Manager analyzes saved transactions.'
        : 'Marketing Manager drafts a campaign for owner review.'
  const agentPreviewResult = previewAgentAction === 'creation'
    ? 'Fill and save the TEST product form'
    : previewAgentAction === 'cms_qa'
      ? 'Save and show the CMS QA report'
    : previewAgentAction === 'security_test'
      ? 'Show the isolated SQL-safety results'
    : previewAgentAction === 'test_cycle'
      ? 'Save the TEST product, sale, tasks, and download the overview report'
    : previewAgentAction === 'analysis'
      ? 'Refresh the inventory list'
      : previewAgentAction === 'sales_analysis'
        ? 'Show sales analysis'
        : 'Show the campaign draft'
  const hasAgentActivity = agentBusy || Boolean(agentAnalysis) || Boolean(agentError) || Boolean(agentCreatedProduct) || Boolean(agentCampaign) || Boolean(formSecurityReport) || Boolean(cmsQAReport) || Boolean(testCycleResult)
  const agentActivityPanel = hasAgentActivity ? (
    <section className={`agent-panel${agentError ? ' failed' : ''}`} aria-live="polite">
      <div className="agent-panel-heading">
        <div className="agent-avatar">AI</div>
        <div>
          <p className="eyebrow">{agentName.toUpperCase()} · {agentOwner === 'security_tester' ? 'LOCAL SQL SAFETY CHECK' : agentOwner === 'cms_qa_agent' ? 'LOCAL CMS QA' : 'CREWAI + GEMINI'}</p>
          <h2>{agentBusy ? `${agentName} is working…` : cmsQAReport ? cmsQAReport.status === 'succeeded' ? 'CMS QA report complete' : 'CMS QA found issues' : agentError ? 'Agent run failed' : formSecurityReport ? 'Form security check complete' : testCycleResult ? 'Full TEST cycle complete' : agentCampaign ? 'Campaign draft ready' : agentCreatedProduct ? 'TEST product added' : 'Agent analysis'}</h2>
        </div>
        {agentRunId !== null && <span className="run-id">Run #{agentRunId}</span>}
      </div>
      <section className={`agent-action-preview ${agentPreviewPhase}`} aria-label="Live agent action preview">
        <div className="agent-preview-heading">
          <div>
            <p className="eyebrow">LIVE AGENT PREVIEW</p>
            <strong>{agentBusy ? 'Following the current step' : agentError ? 'Run stopped' : 'Workflow complete'}</strong>
          </div>
          {agentBusy && <span className="agent-preview-live">LIVE</span>}
        </div>
        <div className="agent-preview-track">
          <svg className="agent-preview-cursor" viewBox="0 0 20 24" aria-hidden="true">
            <path d="M2 1v18l5-5 4 8 3-2-4-8h7L2 1Z" />
          </svg>
          <div className={`agent-preview-step${agentPreviewPhase === 'opening' ? ' active' : ' done'}`}>
            <span className="agent-step-number">1</span>
            <span className="agent-step-copy"><strong>{previewAgentAction === 'creation' ? 'Open Add product form' : previewAgentAction === 'security_test' ? 'Start isolated form checks' : previewAgentAction === 'cms_qa' ? 'Start isolated CMS checks' : 'Task request'}</strong><small>{previewAgentAction === 'creation' ? 'Open the Products page and form' : previewAgentAction === 'security_test' || previewAgentAction === 'cms_qa' ? 'Temporary SQLite only; no business data' : 'Sent to the local business API'}</small></span>
            <span className="agent-step-status">{agentPreviewPhase === 'opening' ? 'OPENING' : previewAgentAction === 'creation' ? 'DONE' : 'SENT'}</span>
          </div>
          <div className={`agent-preview-step${['processing', 'reviewing'].includes(agentPreviewPhase) ? ' active' : agentPreviewPhase === 'failed' ? ' failed' : agentPreviewPhase !== 'opening' ? ' done' : ''}`}>
            <span className="agent-step-number">2</span>
            <span className="agent-step-copy"><strong>{agentPreviewTask}</strong><small>CrewAI and Python process the request</small></span>
            <span className="agent-step-status">{agentPreviewPhase === 'reviewing' ? 'REVIEWING' : agentPreviewPhase === 'processing' ? 'WORKING' : agentPreviewPhase === 'failed' ? 'FAILED' : agentPreviewPhase === 'opening' ? 'WAITING' : 'DONE'}</span>
          </div>
          <div className={`agent-preview-step${['saving', 'refreshing'].includes(agentPreviewPhase) ? ' active' : agentPreviewPhase === 'complete' ? ' done' : ''}`}>
            <span className="agent-step-number">3</span>
            <span className="agent-step-copy"><strong>{agentPreviewResult}</strong><small>{previewAgentAction === 'creation' ? 'Fill and save the product form' : previewAgentAction === 'security_test' || previewAgentAction === 'cms_qa' ? 'Only the QA audit and report are saved' : 'Visible here in the dashboard'}</small></span>
            <span className="agent-step-status">{agentPreviewPhase === 'saving' ? 'SAVING' : agentPreviewPhase === 'refreshing' ? 'UPDATING' : agentPreviewPhase === 'complete' ? 'DONE' : 'WAITING'}</span>
          </div>
        </div>
        <p className="agent-preview-note">{agentOwner === 'cms_qa_agent' ? 'Manual local QA. Functional checks use disposable SQLite; Gemini and external channels are reported as skipped.' : agentOwner === 'security_tester' ? 'Manual, local-only checks. SQL-shaped input runs against a disposable SQLite database.' : 'The same on-screen cursor follows both agents. Product Reviewer must approve the TEST draft before the Python API saves it.'}</p>
      </section>
      {agentBusy ? (
        <div className="agent-progress"><span className="progress-track"><span /></span><p>{agentWorkMessage}</p></div>
      ) : cmsQAReport ? (
        <>
          <div className="agent-analysis">{cmsQAReport.summary}</div>
          <ul className="security-check-list">
            {cmsQAReport.checks.map((check, index) => (
              <li className={check.status} key={`${check.module}:${check.name}:${index}`}>
                <strong>{check.status.toUpperCase()} · {check.module}: {check.name}</strong>
                <span>{check.details}</span>
              </li>
            ))}
          </ul>
          <p className="advisory-note">Disposable SQLite checks · only the audit run and QA report were saved. Open Reports to download the PDF.</p>
          <button className="secondary-button" onClick={() => setView('Reports')} type="button">Open QA report</button>
        </>
      ) : formSecurityReport ? (
        <>
          <div className="agent-analysis">{formSecurityReport.summary}</div>
          <ul className="security-check-list">
            {formSecurityReport.checks.map((check) => (
              <li className={check.passed ? 'passed' : 'failed'} key={check.name}>
                <strong>{check.passed ? 'PASS' : 'FAIL'} · {check.name}</strong>
                <span>{check.details}</span>
              </li>
            ))}
          </ul>
          <p className="advisory-note">Isolated local checks only · no saved products, sales, customers, or messages were changed.</p>
        </>
      ) : agentError ? (
        <div className="agent-message error-notice">{agentError}{agentRunId !== null && <span> Failure recorded in the agent run log.</span>}</div>
      ) : agentCampaign ? (
        <>
          <div className="agent-analysis">{agentAnalysis}</div>
          <div className="campaign-draft">
            <strong>{agentCampaign.campaign_name}</strong>
            <span>Product {agentCampaign.product_sku} · Audience: {agentCampaign.audience}</span>
            <p>{agentCampaign.caption}</p>
            <span>Call to action: {agentCampaign.call_to_action}</span>
            <small>{agentCampaign.data_note}</small>
          </div>
          <p className="advisory-note">Draft only · not published · owner review required.</p>
        </>
      ) : testCycleResult ? (
        <>
          <div className="agent-analysis">{agentAnalysis}</div>
          <div className="agent-created-product">
            <strong>{testCycleResult.product.name}</strong>
            <span>TEST SKU {testCycleResult.product.sku} · receipt {testCycleResult.sale.receipt_number} · task saved · overview report PDF downloaded</span>
          </div>
          <p className="advisory-note">Local TEST transaction only · TEST stock decremented · excluded from real revenue.</p>
        </>
      ) : agentCreatedProduct ? (
        <>
          <div className="agent-analysis">{agentAnalysis}</div>
          <div className="agent-created-product"><strong>{agentCreatedProduct.name}</strong><span>SKU {agentCreatedProduct.sku} · {formatCurrency(agentCreatedProduct.price)} · {agentCreatedProduct.stock} in stock</span></div>
          <p className="advisory-note">Synthetic TEST data · saved to the local catalog · Run recorded in the agent log.</p>
        </>
      ) : (
        <>
          <div className="agent-analysis">{agentAnalysis}</div>
          <p className="advisory-note">{agentOwner === 'sales_manager' ? 'Sales analysis only · TEST transactions are identified separately.' : 'Advice only · no inventory, pricing, or product records were changed.'}</p>
        </>
      )}
    </section>
  ) : null

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a className="brand" href="/" aria-label="Ledgerly home">
          <span className="brand-mark">L</span>
          <span><strong>Ledgerly</strong><small>BUSINESS MANAGER</small></span>
        </a>
        <div className="workspace-label">WORKSPACE</div>
        <nav className="navigation" aria-label="Main navigation">
          {navigation.map((item) => (
            <button
              className={`nav-item${view === item.label ? ' selected' : ''}`}
              data-agent-target={
                item.label === 'Products'
                  ? 'products-tab'
                  : item.label === 'Sales & POS'
                    ? 'sales-tab'
                    : item.label === 'Customers'
                      ? 'customers-tab'
                      : item.label === 'Inbox'
                        ? 'inbox-tab'
                    : item.label === 'Tasks'
                      ? 'tasks-tab'
                      : item.label === 'Reports'
                        ? 'reports-tab'
                        : undefined
              }
              key={item.label}
              onClick={() => setView(item.label)}
              type="button"
            >
              <span className="nav-symbol" aria-hidden="true">{item.symbol}</span>
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <button className="nav-item settings-item" disabled type="button">
            <span className="nav-symbol" aria-hidden="true">ST</span>
            <span>Settings</span>
            <span className="nav-lock" aria-label="Coming soon">·</span>
          </button>
          <div className="profile">
            <div className="avatar" aria-hidden="true">{user?.name.slice(0, 1) ?? 'U'}</div>
            <div className="profile-copy">
              <strong>{user?.name ?? 'Signed in'}</strong>
              <span>{user?.email}</span>
            </div>
            <button className="sign-out-button" onClick={signOut} type="button">Sign out</button>
          </div>
        </div>
      </aside>

      <main className="main-content">
        <header className="topbar">
          <div className="breadcrumb">Workspace <span>/</span> {view}</div>
          <div className="topbar-status-group">
            {token && user && (
              <div className={`auto-demo-pill${autoScheduleActive ? ' enabled' : ' paused'}`} role="status" aria-live="polite">
                <span className="auto-demo-dot" aria-hidden="true" />
                <span><strong>Auto demo {autoScheduleActive ? 'ON' : automaticProductCount === null ? 'CHECKING' : 'PAUSED'}</strong><small>1 min · {automaticProductCount ?? '…'}/{MAX_AUTO_PRODUCTS}</small></span>
              </div>
            )}
            {agentBusy && (
              <div className="active-agent-pill" role="status" aria-live="polite">
                <span className="active-agent-dot" aria-hidden="true" />
                <span className="active-agent-copy">
                  <strong>{agentName} Agent</strong>
                  <span>{agentTask}</span>
                </span>
                <span className="active-agent-label">WORKING</span>
              </div>
            )}
            <div className={`connection-pill ${apiStatus}`} role="status" aria-live="polite">
              <span className="connection-dot" />
              {apiStatus === 'online' ? 'Backend connected' : apiStatus === 'offline' ? 'Backend unavailable' : 'Checking backend'}
              {apiStatus === 'offline' && <button className="retry-button" onClick={() => { setApiStatus('checking'); void checkApi() }} type="button">Retry</button>}
            </div>
          </div>
        </header>

        <div className="page-content">
          {testCycleResult && (
            <div className="notice success-notice" role="status">
              Full TEST cycle complete: {testCycleResult.product.sku} · receipt {testCycleResult.sale.receipt_number} · internal tasks saved · overview report PDF downloaded.
            </div>
          )}
          {view === 'Overview' ? (
            <>
              <section className="welcome-row">
                <div>
                  <p className="eyebrow">BUSINESS OVERVIEW</p>
                  <h1>Your business, at a glance.</h1>
                  <p className="welcome-copy">This workspace uses saved records only. No sample sales or customer activity is shown.</p>
                </div>
                <button className="primary-button" onClick={() => setView('Products')} type="button">Open products</button>
              </section>
              <section className="metric-grid" aria-label="Business metrics">
                {[
                  { label: 'Products', value: String(products.length), detail: 'Saved catalog records' },
                  { label: 'Low stock', value: String(lowStockCount), detail: 'At or below saved threshold' },
                  { label: 'Sales', value: String(salesSummary.sales_count), detail: `${formatCurrency(salesSummary.revenue)} · last ${salesSummary.period_days} days` },
                  { label: 'Customers', value: '—', detail: 'Open Customers to add local contacts' },
                ].map((metric) => (
                  <article className="metric-card" key={metric.label}>
                    <div className="metric-heading"><span>{metric.label}</span><span className="metric-indicator">—</span></div>
                    <div className="metric-value">{metric.value}</div>
                    <p>{metric.detail}</p>
                  </article>
                ))}
              </section>
              <section className="setup-card">
                <div className="setup-illustration" aria-hidden="true">
                  <span className="setup-orbit orbit-one" /><span className="setup-orbit orbit-two" /><span className="setup-center">L</span>
                </div>
                <div className="setup-copy">
                  <p className="eyebrow">LIVE AGENT TEST</p>
                  <h2>Review real saved inventory with the Product Manager</h2>
                  <p>The agent reads product stock and thresholds, then returns advice only. It cannot change records or invent sales history.</p>
                  <button className="text-button" onClick={() => setView('Products')} type="button">View {demoCount} TEST product{demoCount === 1 ? '' : 's'} →</button>
                </div>
                <div className="setup-status"><span className={`status-check ${apiStatus === 'online' ? 'complete' : ''}`}>{apiStatus === 'online' ? '✓' : '!'}</span><span>API {apiStatus}</span></div>
              </section>
            </>
          ) : view === 'Sales & POS' ? (
            <>
              <section className="welcome-row">
                <div>
                  <p className="eyebrow">POINT OF SALE · SAVED TRANSACTIONS</p>
                  <h1>Sales &amp; POS</h1>
                  <p className="welcome-copy">Checkout uses saved product prices and stock. TEST-product sales are labeled and excluded from real revenue.</p>
                </div>
              </section>
              <section className="sales-summary-grid">
                <article className="metric-card"><div className="metric-heading"><span>Real sales</span></div><div className="metric-value">{salesSummary.sales_count}</div><p>Last {salesSummary.period_days} days</p></article>
                <article className="metric-card"><div className="metric-heading"><span>Real revenue</span></div><div className="metric-value">{formatCurrency(salesSummary.revenue)}</div><p>TEST sales excluded</p></article>
                <article className="metric-card"><div className="metric-heading"><span>Real units</span></div><div className="metric-value">{salesSummary.units_sold}</div><p>From saved completed sales</p></article>
              </section>
              {salesError && <div className="notice error-notice" role="alert">{salesError}</div>}
              <form className="pos-checkout-card" onSubmit={handleCheckout}>
                <div><p className="eyebrow">NEW CHECKOUT</p><h2>Record a sale</h2><p>Prices and totals are calculated by the server from the saved catalog.</p></div>
                <div className="pos-fields">
                  <label>Product
                    <select
                      data-agent-target="test-sale-product"
                      onChange={(event) => setSaleProductId(event.target.value)}
                      required
                      value={saleProductId || String(products.find((product) => product.stock > 0)?.id ?? '')}
                    >
                      <option value="" disabled>Select in-stock product</option>
                      {products.filter((product) => product.stock > 0).map((product) => (
                        <option key={product.id} value={product.id}>{product.name} · {formatCurrency(product.price)} · {product.stock} left{product.is_demo ? ' · TEST' : ''}</option>
                      ))}
                    </select>
                  </label>
                  <label>Quantity<input data-agent-target="test-sale-quantity" min="1" max="10000" onChange={(event) => setSaleQuantity(event.target.value)} required type="number" value={saleQuantity} /></label>
                  <label>Payment
                    <select data-agent-target="test-sale-payment" onChange={(event) => setPaymentMethod(event.target.value)} value={paymentMethod}>
                      <option value="cash">Cash</option><option value="card">Card</option><option value="other">Other</option>
                    </select>
                  </label>
                  <button className="primary-button" data-agent-target="test-sale-submit" disabled={checkoutBusy || products.every((product) => product.stock <= 0)} type="submit">{checkoutBusy ? 'Saving sale…' : 'Complete sale'}</button>
                </div>
              </form>
              <section className="products-panel">
                <div className="panel-title-row"><div><p className="eyebrow">RECENT ACTIVITY</p><h2>Saved sales</h2></div><span className="panel-count">Latest {sales.length}</span></div>
                {sales.length === 0 ? (
                  <div className="empty-state"><span className="empty-mark">SA</span><h2>No sales saved yet</h2><p>Complete a checkout with a saved product. The Sales Manager will use these actual records.</p></div>
                ) : (
                  <div className="sales-list">
                    {sales.map((sale) => (
                      <article className="sale-row" key={sale.id}>
                        <div><strong>{sale.receipt_number}{sale.is_demo && <span className="test-badge">TEST</span>}</strong><span>{new Date(sale.sold_at).toLocaleString()} · {sale.payment_method}</span><small>{sale.items.map((item) => `${item.name} × ${item.quantity}`).join(', ')}</small></div>
                        <strong>{formatCurrency(sale.total)}</strong>
                      </article>
                    ))}
                  </div>
                )}
              </section>
            </>
          ) : isWorkspaceModuleView(view) ? (
            <WorkspaceModules
              agentAnalysis={agentAnalysis}
              agentBusy={agentBusy}
              agentError={agentError}
              campaign={agentCampaign}
              testSaleId={testCycleSaleId}
              onWorkspaceOperation={(kind, operation) => {
                workspaceOperationRef.current = { kind, promise: operation }
              }}
              onRunInventoryAnalysis={() => void runProductAgent()}
              onRunMarketing={() => void runMarketingAgent()}
              products={products}
              salesSummary={salesSummary}
              token={token ?? ''}
              view={view}
            />
          ) : view === 'AI agents' ? (
            <>
              <section className="welcome-row">
                <div>
                  <p className="eyebrow">CREWAI · GEMINI · AUDITED</p>
                  <h1>AI agent workspace</h1>
                  <p className="welcome-copy">Run agents on saved records. Recommendations and campaign drafts do not change business data or publish externally.</p>
                </div>
              </section>
              <section className="agent-roster" aria-label="Available AI agents">
                <article className="agent-roster-card">
                  <div><p className="eyebrow">AGENT 2 · CATALOG</p><h2>Product Manager</h2><p>Reviews saved stock or creates a synthetic TEST product.</p></div>
                  <div className="agent-card-actions">
                    <button className="secondary-button" disabled={agentBusy || products.length === 0} onClick={() => void runProductAgent()} type="button">Analyze inventory</button>
                    <button className="primary-button" disabled={agentBusy} onClick={() => void createProductWithAgent()} type="button">Create TEST product</button>
                  </div>
                </article>
                <article className="agent-roster-card">
                  <div><p className="eyebrow">MANUAL · LOCAL CMS VALIDATION</p><h2>Full TEST cycle</h2><p>Create and review one TEST product, record its POS sale, then save an internal task run and overview report.</p></div>
                  <div className="agent-card-actions">
                    <button className="primary-button" data-agent-target="run-test-cycle" disabled={agentBusy} onClick={() => void runFullTestCycle()} type="button">Run full TEST cycle</button>
                  </div>
                </article>
                <article className="agent-roster-card">
                  <div><p className="eyebrow">MANUAL · LOCAL CMS QA</p><h2>CMS QA Agent</h2><p>Checks core products, POS, customers, inbox, approvals, tasks, reports, and form safety using disposable SQLite. Only the QA audit and report are saved; Gemini and external channels are marked skipped.</p></div>
                  <div className="agent-card-actions">
                    <button className="primary-button" data-agent-target="run-cms-qa" disabled={agentBusy} onClick={() => void runCMSQAAgent()} type="button">{agentBusy && agentAction === 'cms_qa' ? 'Running CMS checks…' : 'Run CMS QA'}</button>
                  </div>
                </article>
                <article className="agent-roster-card">
                  <div><p className="eyebrow">MANUAL · LOCAL SECURITY TEST</p><h2>Form Security Tester</h2><p>Checks product, POS, customer, and inbox SQL handling using fixed test inputs in a disposable SQLite database. It never tests external targets or changes saved records.</p></div>
                  <div className="agent-card-actions">
                    <button className="primary-button" data-agent-target="run-form-security-check" disabled={agentBusy} onClick={() => void runFormSecurityTester()} type="button">{agentBusy && agentAction === 'security_test' ? 'Running local checks…' : 'Run form security checks'}</button>
                  </div>
                </article>
                <article className="agent-roster-card">
                  <div><p className="eyebrow">AGENT 1 · REVENUE</p><h2>Sales Manager</h2><p>Analyzes saved sales from the last 30 days. TEST sales stay identified as demo.</p></div>
                  <div className="agent-card-actions"><button className="secondary-button" disabled={agentBusy || sales.length === 0} onClick={() => void runSalesAgent()} type="button">Analyze saved sales</button></div>
                </article>
                <article className="agent-roster-card">
                  <div><p className="eyebrow">AGENT 3 · CAMPAIGNS</p><h2>Marketing Manager</h2><p>Drafts copy from saved products and sales; no publishing, spend, or discounts.</p></div>
                  <div className="agent-card-actions"><button className="secondary-button" disabled={agentBusy || products.every((product) => product.stock <= 0)} onClick={() => void runMarketingAgent()} type="button">Draft campaign</button></div>
                </article>
                <article className="agent-roster-card agent-unavailable">
                  <div><p className="eyebrow">CHANNEL INTEGRATIONS</p><h2>WhatsApp / Meta inbox</h2><p>Not connected yet. No conversations are invented or sent.</p></div>
                  <span className="coming-soon-badge">Not connected</span>
                </article>
              </section>
            </>
          ) : (
            <>
              <section className="welcome-row product-title-row">
                <div>
                  <p className="eyebrow">CATALOG · LIVE DATA</p>
                  <h1>Products</h1>
                  <p className="welcome-copy">{products.length} saved products · {demoCount} clearly marked TEST record{demoCount === 1 ? '' : 's'}</p>
                </div>
                <div className="product-actions">
                <button className="secondary-button" disabled={agentBusy} onClick={() => void createProductWithAgent()} type="button">
                  {agentBusy && agentAction === 'creation' ? <><span className="button-spinner" /> Agent creating…</> : 'Ask AI to add TEST product'}
                </button>
                <button className="secondary-button" disabled={products.length === 0 || agentBusy} onClick={() => void runProductAgent()} type="button">
                  {agentBusy && agentAction === 'analysis' ? <><span className="button-spinner" /> Agent analyzing…</> : 'Analyze with Gemini'}
                </button>
                  <button className="primary-button" data-agent-target="add-product" onClick={() => setShowProductForm((current) => !current)} type="button">
                    {showProductForm ? 'Close form' : 'Add product'}
                  </button>
                </div>
              </section>

              <section className={`auto-demo-card${autoDemoEnabled ? ' running' : ''}`} aria-label="Automatic TEST product schedule">
                <div>
                  <p className="eyebrow">AUTOMATIC DEMO</p>
                  <strong>
                    {automaticProductCount === null
                      ? 'Checking the automatic TEST product limit…'
                      : automaticProductLimitReached
                        ? 'Automatic product limit reached; schedule paused'
                        : autoScheduleActive
                          ? 'Product Manager drafts and Product Reviewer approves every minute'
                          : 'Automatic product creation is paused'}
                  </strong>
                  <p>Runs only while this dashboard is open. Maximum {MAX_AUTO_PRODUCTS} automatic products; {automaticProductCount ?? 'checking'} created.</p>
                  {autoDemoError && <p className="notice error-notice" role="alert">{autoDemoError} The automatic schedule remains paused.</p>}
                </div>
                <button
                  className="secondary-button"
                  disabled={automaticProductCount === null || automaticProductLimitReached}
                  onClick={() => setAutoDemoEnabled((enabled) => !enabled)}
                  type="button"
                >
                  {automaticProductCount === null
                    ? 'Checking limit…'
                    : automaticProductLimitReached
                      ? 'Limit reached'
                      : autoDemoEnabled
                        ? 'Pause schedule'
                        : 'Resume schedule'}
                </button>
              </section>

              {productsError && <div className="notice error-notice" role="alert">{productsError}</div>}

              {showProductForm && (
                <form className="product-form" onSubmit={handleCreateProduct}>
                  <div className="form-heading">
                    <div><p className="eyebrow">NEW CATALOG RECORD</p><h2>Add a product</h2></div>
                    <label className="demo-toggle"><input checked={productForm.is_demo} disabled={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} onChange={(event) => setProductForm({ ...productForm, is_demo: event.target.checked })} type="checkbox" /> Mark as TEST / demo data</label>
                  </div>
                  <div className="form-grid">
                    <label>Product name<input data-agent-target="product-name" onChange={(event) => setProductForm({ ...productForm, name: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} required value={productForm.name} /></label>
                    <label>SKU<input data-agent-target="product-sku" onChange={(event) => setProductForm({ ...productForm, sku: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} required value={productForm.sku} /></label>
                    <label>Category<input data-agent-target="product-category" onChange={(event) => setProductForm({ ...productForm, category: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} value={productForm.category} /></label>
                    <label>Price<input data-agent-target="product-price" min="0" onChange={(event) => setProductForm({ ...productForm, price: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} required step="0.01" type="number" value={productForm.price} /></label>
                    <label>Unit cost<input data-agent-target="product-cost" min="0" onChange={(event) => setProductForm({ ...productForm, cost: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} step="0.01" type="number" value={productForm.cost} /></label>
                    <label>Stock quantity<input data-agent-target="product-stock" min="0" onChange={(event) => setProductForm({ ...productForm, stock: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} required step="1" type="number" value={productForm.stock} /></label>
                    <label>Low-stock threshold<input data-agent-target="product-threshold" min="0" onChange={(event) => setProductForm({ ...productForm, low_stock_threshold: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} required step="1" type="number" value={productForm.low_stock_threshold} /></label>
                    <label className="form-description">Description<textarea data-agent-target="product-description" onChange={(event) => setProductForm({ ...productForm, description: event.target.value })} readOnly={agentDraftRunId !== null || (agentBusy && agentAction === 'creation')} rows={2} value={productForm.description} /></label>
                  </div>
                  <div className="form-actions">
                    <span>Demo records are stored locally and labeled TEST.</span>
                    {agentDraftRunId !== null ? (
                      <button className="primary-button" data-agent-target="save-product" disabled={busy || (agentBusy && !agentFormReady)} type="submit">{busy ? 'Saving…' : 'Save product'}</button>
                    ) : (
                      <button className="primary-button" disabled={busy || (agentBusy && agentAction === 'creation')} type="submit">{busy ? 'Saving…' : 'Save product'}</button>
                    )}
                  </div>
                </form>
              )}

              <section className="products-panel">
                {products.length === 0 ? (
                  <div className="empty-state"><span className="empty-mark">PR</span><h2>No products saved yet</h2><p>Add a product to your catalog. The AI agent only analyzes records saved here.</p><button className="primary-button" onClick={() => setShowProductForm(true)} type="button">Add first product</button></div>
                ) : (
                  <div className="product-table-wrap">
                    <table className="product-table">
                      <thead><tr><th>Product</th><th>SKU</th><th>Price</th><th>Stock</th><th>Status</th></tr></thead>
                      <tbody>
                        {products.map((product) => (
                          <tr key={product.id}>
                            <td><strong>{product.name}</strong><span className="product-category">{product.category || 'Uncategorized'}</span></td>
                            <td className="sku-cell">{product.sku}{product.is_demo && <span className="test-badge">TEST</span>}</td>
                            <td>{formatCurrency(product.price)}</td>
                            <td>{product.stock}<span className="stock-threshold"> / threshold {product.low_stock_threshold}</span></td>
                            <td><span className={`stock-badge ${product.stock_status}`}>{product.stock_status.replace('_', ' ')}</span></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

            </>
          )}
          {agentActivityPanel}
          <footer className="page-footer">Ledgerly Business Manager <span>·</span> Local development workspace</footer>
        </div>
      </main>
      {agentBusy && agentCursor.visible && (
        <div
          className={`agent-live-cursor${agentCursor.clicking ? ' clicking' : ''}`}
          ref={agentCursorElementRef}
          style={{ left: agentCursor.left, top: agentCursor.top }}
          aria-hidden="true"
        >
          <svg viewBox="0 0 20 24">
            <path d="M2 1v18l5-5 4 8 3-2-4-8h7L2 1Z" />
          </svg>
          <span>{agentName} · {agentCursor.label}</span>
        </div>
      )}
    </div>
  )
}

export default App
