# Web panel

React + TypeScript (Vite) form for furniture-ingest: type dimensions, press
**Generate model**, preview the result in 3D and download the OBJ.

```bash
npm install
npm run build   # -> dist/, served at / by `uv run furniture-ingest serve`
npm run dev     # http://localhost:5173 with hot reload; API calls are proxied to :8000
npm run lint
```

- `src/api.ts` typed calls to the HTTP API (`/options`, `/products`)
- `src/ProductForm.tsx` the form (unit conversion, plausible ranges, field errors)
- `src/Result.tsx` progress steps, 3D preview (`<model-viewer>`, lazy-loaded), downloads
