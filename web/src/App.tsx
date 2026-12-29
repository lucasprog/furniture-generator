import { useEffect, useRef, useState } from 'react'
import { ProductForm } from './ProductForm'
import { Progress, Result } from './Result'
import {
  FieldErrors, FINAL_STATUSES, getOptions, getStatus, submitProduct,
  type FieldError, type Options, type ProductInput, type ProductStatus,
} from './api'

const POLL_MS = 1000

export default function App() {
  const [options, setOptions] = useState<Options | null>(null)
  const [fieldErrors, setFieldErrors] = useState<FieldError[]>([])
  const [error, setError] = useState<string | null>(null)
  const [sku, setSku] = useState<string | null>(null)
  const [product, setProduct] = useState<ProductStatus | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    getOptions().then(setOptions).catch((e) => setError(`Cannot reach the API: ${e.message}`))
  }, [])

  // Poll the product status once a second until the background job is finished.
  useEffect(() => {
    if (!sku) return
    let cancelled = false
    const poll = async () => {
      try {
        const next = await getStatus(sku)
        if (cancelled) return
        setProduct(next)
        if (!FINAL_STATUSES.has(next.status)) timer.current = window.setTimeout(poll, POLL_MS)
      } catch (e) {
        if (!cancelled) setError((e as Error).message)
      }
    }
    poll()
    return () => {
      cancelled = true
      window.clearTimeout(timer.current)
    }
  }, [sku])

  async function generate(input: ProductInput) {
    setFieldErrors([])
    setError(null)
    setSubmitting(true)
    try {
      await submitProduct(input)
      // Only now drop the previous model: if the submission is rejected there is no new job
      // to wait for, so the page must stay on the finished one.
      setProduct(null)
      setSku(input.sku)
    } catch (e) {
      if (e instanceof FieldErrors) setFieldErrors(e.errors)
      else setError((e as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  const jobRunning = sku !== null && (product === null || !FINAL_STATUSES.has(product.status))
  const busy = submitting || jobRunning

  return (
    <main>
      <header>
        <h1>Furniture generator</h1>
        <p>Type the dimensions, press <strong>Generate model</strong>, and download the OBJ.</p>
      </header>
      {error && <p className="banner error">{error}</p>}
      <div className="layout">
        {options && (
          <ProductForm options={options} busy={busy} errors={fieldErrors} onSubmit={generate} />
        )}
        <section>
          {sku && <Progress status={product?.status ?? 'queued'} />}
          {product && FINAL_STATUSES.has(product.status) && <Result product={product} />}
          {!sku && <div className="card empty">Your model will appear here.</div>}
        </section>
      </div>
    </main>
  )
}
