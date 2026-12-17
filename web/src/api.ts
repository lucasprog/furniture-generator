// Typed wrappers around the furniture-ingest HTTP API.

export type Category = 'table' | 'chair' | 'shelf' | 'sofa'
export type Dim = 'width' | 'depth' | 'height'

export interface Options {
  categories: Category[]
  units: string[]
  plausible_ranges_m: Record<Category, Record<Dim, [number, number]>>
  /** Recipes per category; the first one is the default. */
  variants: Record<Category, string[]>
  leg_styles: string[]
  /** Categories whose recipes have legs (a shelf stands on a plinth). */
  leg_style_categories: Category[]
}

/** One field problem from POST /products (HTTP 422). */
export interface FieldError {
  field: string
  code: string
  message: string
  suggestion: string | null
}

export interface FailedCheck {
  check: string
  severity: string
  message: string
  suggestion: string | null
}

export interface ProductStatus {
  sku: string
  status: string
  category: Category
  variant: string | null
  leg_style: string | null
  dimensions_m: Record<Dim, number>
  asset: null | {
    id: number
    status: string
    triangle_count: number | null
    error: string | null
    timings_s: Record<string, number>
    failed_checks: FailedCheck[]
    links: { glb: string; obj: string; fbx: string; thumbnail: string; report: string }
  }
}

export interface ProductInput {
  sku: string
  name: string
  category: Category
  width: number
  depth: number
  height: number
  unit: string
  material: string
  color?: string
  shelf_count?: number
  variant?: string
  leg_style?: string
}

/** Statuses after which the background job will not change anything any more. */
export const FINAL_STATUSES = new Set(['validated', 'invalid', 'generation_failed', 'error'])

export class FieldErrors extends Error {
  errors: FieldError[]
  constructor(errors: FieldError[]) {
    super('invalid product')
    this.errors = errors
  }
}

async function failure(resp: Response): Promise<Error> {
  const body = await resp.json().catch(() => null)
  if (resp.status === 422 && Array.isArray(body?.detail) && body.detail[0]?.field) {
    return new FieldErrors(body.detail as FieldError[])
  }
  const detail = typeof body?.detail === 'string' ? body.detail : resp.statusText
  return new Error(`${resp.status}: ${detail}`)
}

export async function getOptions(): Promise<Options> {
  const resp = await fetch('/options')
  if (!resp.ok) throw await failure(resp)
  return resp.json()
}

export async function submitProduct(input: ProductInput): Promise<void> {
  const resp = await fetch('/products', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  })
  if (!resp.ok) throw await failure(resp)
}

export async function getStatus(sku: string): Promise<ProductStatus> {
  const resp = await fetch(`/products/${encodeURIComponent(sku)}`)
  if (!resp.ok) throw await failure(resp)
  return resp.json()
}
