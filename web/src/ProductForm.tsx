import { useState, type FormEvent } from 'react'
import type { Category, Dim, FieldError, Options, ProductInput } from './api'

const MATERIALS = ['oak', 'walnut', 'ash', 'pine', 'wood', 'lacquer', 'metal', 'steel',
  'fabric', 'leather', 'plastic']
const TO_METERS: Record<string, number> = { m: 1, cm: 0.01, mm: 0.001, in: 0.0254 }
const DIMS: { key: Dim; label: string; axis: string }[] = [
  { key: 'width', label: 'Width', axis: 'X' },
  { key: 'depth', label: 'Depth', axis: 'Y' },
  { key: 'height', label: 'Height', axis: 'Z' },
]
const DEFAULT_SIZE_CM: Record<Category, Record<Dim, number>> = {
  table: { width: 140, depth: 80, height: 75 },
  chair: { width: 45, depth: 50, height: 85 },
  shelf: { width: 80, depth: 30, height: 180 },
  sofa: { width: 200, depth: 90, height: 80 },
}

function newSku(category: Category): string {
  return `PANEL-${category.toUpperCase()}-${Date.now().toString(36).toUpperCase()}`
}

function round(n: number): number {
  return Math.round(n * 100) / 100
}

interface Props {
  options: Options
  busy: boolean
  errors: FieldError[]
  onSubmit: (input: ProductInput) => void
}

export function ProductForm({ options, busy, errors, onSubmit }: Props) {
  const [category, setCategory] = useState<Category>('table')
  const [unit, setUnit] = useState('cm')
  const [size, setSize] = useState<Record<Dim, string>>({ width: '140', depth: '80', height: '75' })
  const [material, setMaterial] = useState('oak')
  const [useColor, setUseColor] = useState(false)
  const [color, setColor] = useState('#8b5a2b')
  const [shelves, setShelves] = useState('4')
  const [name, setName] = useState('')
  const [variant, setVariant] = useState(options.variants.table[0])
  const [legStyle, setLegStyle] = useState('') // '' = the recipe's own default

  const variants = options.variants[category]
  const hasLegs = options.leg_style_categories.includes(category)

  const errorFor = (field: string) => errors.find((e) => e.field === field)

  function changeCategory(next: Category) {
    setCategory(next)
    setVariant(options.variants[next][0])
    // Fill in a typical size for the new category, in the unit currently selected.
    const cm = DEFAULT_SIZE_CM[next]
    const factor = TO_METERS.cm / TO_METERS[unit]
    setSize({
      width: String(round(cm.width * factor)),
      depth: String(round(cm.depth * factor)),
      height: String(round(cm.height * factor)),
    })
  }

  function changeUnit(next: string) {
    // Convert the typed numbers so the furniture keeps its real size.
    const factor = TO_METERS[unit] / TO_METERS[next]
    setSize((s) => {
      const out = { ...s }
      for (const { key } of DIMS) {
        const value = parseFloat(s[key])
        if (!Number.isNaN(value)) out[key] = String(round(value * factor))
      }
      return out
    })
    setUnit(next)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    onSubmit({
      sku: newSku(category),
      name: name.trim() || `Panel ${category}`,
      category,
      width: parseFloat(size.width),
      depth: parseFloat(size.depth),
      height: parseFloat(size.height),
      unit,
      material,
      ...(useColor ? { color } : {}),
      ...(category === 'shelf' ? { shelf_count: parseInt(shelves, 10) } : {}),
      variant,
      ...(hasLegs && legStyle ? { leg_style: legStyle } : {}),
    })
  }

  return (
    <form className="card form" onSubmit={submit}>
      <h2>Product</h2>

      <label>
        Category
        <select value={category} onChange={(e) => changeCategory(e.target.value as Category)}>
          {options.categories.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      </label>

      {variants.length > 1 && (
        <label className={errorFor('variant') ? 'invalid' : ''}>
          Variant
          <select value={variant} onChange={(e) => setVariant(e.target.value)}>
            {variants.map((v) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>
          {errorFor('variant') && <FieldMessage error={errorFor('variant')!} />}
        </label>
      )}

      <label>
        Name <span className="hint">optional</span>
        <input value={name} placeholder={`Panel ${category}`} onChange={(e) => setName(e.target.value)} />
      </label>

      <fieldset>
        <legend>
          Dimensions
          <select className="unit" value={unit} onChange={(e) => changeUnit(e.target.value)}>
            {options.units.map((u) => (
              <option key={u} value={u}>{u}</option>
            ))}
          </select>
        </legend>
        {DIMS.map(({ key, label, axis }) => {
          const [low, high] = options.plausible_ranges_m[category][key]
          const toUnit = (m: number) => round(m / TO_METERS[unit])
          const error = errorFor(key)
          return (
            <label key={key} className={error ? 'invalid' : ''}>
              {label} <span className="hint">{axis} · {toUnit(low)}–{toUnit(high)} {unit}</span>
              <input
                type="number"
                step="any"
                min="0"
                required
                value={size[key]}
                onChange={(e) => setSize({ ...size, [key]: e.target.value })}
              />
              {error && <FieldMessage error={error} />}
            </label>
          )
        })}
        {errorFor('unit') && <FieldMessage error={errorFor('unit')!} />}
      </fieldset>

      <label className={errorFor('material') ? 'invalid' : ''}>
        Material
        <select value={material} onChange={(e) => setMaterial(e.target.value)}>
          {MATERIALS.map((m) => (
            <option key={m} value={m}>{m}</option>
          ))}
        </select>
      </label>

      <label className={`inline ${errorFor('color') ? 'invalid' : ''}`}>
        <input type="checkbox" checked={useColor} onChange={(e) => setUseColor(e.target.checked)} />
        Custom color
        <input
          type="color"
          value={color}
          disabled={!useColor}
          onChange={(e) => setColor(e.target.value)}
        />
        {!useColor && <span className="hint">material's default</span>}
      </label>

      {hasLegs && (
        <label className={errorFor('leg_style') ? 'invalid' : ''}>
          Leg style
          <select value={legStyle} onChange={(e) => setLegStyle(e.target.value)}>
            <option value="">default for a {category}</option>
            {options.leg_styles.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          {errorFor('leg_style') && <FieldMessage error={errorFor('leg_style')!} />}
        </label>
      )}

      {category === 'shelf' && (
        <label className={errorFor('shelf_count') ? 'invalid' : ''}>
          Shelves <span className="hint">1–12</span>
          <input type="number" min="1" max="12" step="1" value={shelves}
            onChange={(e) => setShelves(e.target.value)} />
          {errorFor('shelf_count') && <FieldMessage error={errorFor('shelf_count')!} />}
        </label>
      )}

      {errors
        .filter((e) => !['width', 'depth', 'height', 'unit', 'shelf_count', 'variant', 'leg_style'].includes(e.field))
        .map((e) => <FieldMessage key={e.field + e.code} error={e} />)}

      <button type="submit" disabled={busy}>
        {busy ? 'Generating…' : 'Generate model'}
      </button>
    </form>
  )
}

function FieldMessage({ error }: { error: FieldError }) {
  return (
    <span className="error">
      {error.message}
      {error.suggestion && <em> — {error.suggestion}</em>}
    </span>
  )
}
