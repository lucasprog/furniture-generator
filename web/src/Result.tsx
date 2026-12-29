import { useEffect } from 'react'
import type { ProductStatus } from './api'

// <model-viewer> bundles three.js (~1 MB). Load it only once there is a model to show,
// so the form itself opens instantly.
function useModelViewer() {
  useEffect(() => {
    import('@google/model-viewer')
  }, [])
}

const STEPS = [
  { key: 'queued', label: 'Queued' },
  { key: 'generating', label: 'Building in Blender' },
  { key: 'validating', label: 'Validating' },
  { key: 'done', label: 'Done' },
]

function stepIndex(status: string): number {
  if (status === 'queued') return 0
  if (status === 'generating') return 1
  if (status === 'generated' || status === 'validating') return 2
  return 3
}

export function Progress({ status }: { status: string }) {
  const current = stepIndex(status)
  return (
    <ol className="steps">
      {STEPS.map((step, i) => (
        <li key={step.key} className={i < current ? 'done' : i === current ? 'active' : ''}>
          {step.label}
        </li>
      ))}
    </ol>
  )
}

export function Result({ product }: { product: ProductStatus }) {
  useModelViewer()
  const asset = product.asset
  if (!asset) return null
  const failed = product.status === 'generation_failed' || product.status === 'error'
  const version = `?v=${asset.id}` // a new asset id = a new file, so skip the browser cache
  const d = product.dimensions_m
  const total = Object.values(asset.timings_s).reduce((a, b) => a + b, 0)

  if (failed) {
    return (
      <div className="card result">
        <h2>Generation failed</h2>
        <pre className="error">{asset.error ?? 'Unknown error (see server log)'}</pre>
      </div>
    )
  }

  return (
    <div className="card result">
      <h2>
        {product.sku}
        <span className={`badge ${product.status}`}>{product.status}</span>
      </h2>
      <p className="meta">
        {product.category}
        {product.variant && product.variant !== 'standard' && <> · {product.variant}</>}
        {product.leg_style && <> · {product.leg_style} legs</>} · {d.width} × {d.depth} × {d.height} m · {asset.triangle_count?.toLocaleString('en-US')} triangles
        {total > 0 && <> · Blender {total.toFixed(1)} s</>}
      </p>

      <model-viewer
        src={asset.links.glb + version}
        poster={asset.links.thumbnail + version}
        alt={`3D preview of ${product.sku}`}
        camera-controls
        shadow-intensity="1"
        exposure="1"
      />

      <div className="downloads">
        <a className="button" href={asset.links.obj}>Download OBJ</a>
        <a className="button secondary" href={asset.links.fbx}>Download FBX</a>
        <a className="button secondary" href={asset.links.glb} download>Download GLB</a>
        <a className="button secondary" href={asset.links.report} target="_blank" rel="noreferrer">
          Validation report
        </a>
      </div>

      {asset.failed_checks.length === 0 ? (
        <p className="ok">All validation checks passed.</p>
      ) : (
        <ul className="checks">
          {asset.failed_checks.map((c) => (
            <li key={c.check} className={c.severity}>
              <strong>{c.check}</strong> ({c.severity}): {c.message}
              {c.suggestion && <em> — {c.suggestion}</em>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
