# Browser test script (Claude in Chrome)

1. Start the server with a throwaway database, so test products stay out of the real catalog:

   ```bash
   FI_DB_PATH=var/browser-test/furniture.db FI_OUTPUT_DIR=var/browser-test/assets \
     uv run furniture-ingest serve
   ```

2. Open <http://127.0.0.1:8000/> in Chrome and open the Claude extension. After rebuilding the
   panel (`npm run build` in `web/`), press Ctrl+Shift+R first: Chrome may keep showing the old
   build from its cache.
3. Paste everything inside the block below.

```text
Test the web app in this tab: http://127.0.0.1:8000/ (a furniture 3D model generator).
Run the tests in order. Stay on this site. Do not fix or work around problems: record
what you see and go on. Generating a model takes about 10 seconds; if it is not finished after
60 seconds, mark the test FAIL. Do not download files.

T1 - Page loads
- Reload the page.
- Expect: title "Furniture generator", category "table", dimensions 140 / 80 / 75 cm, an
  enabled "Generate model" button, and the text "Your model will appear here."

T2 - Impossible size is rejected
- Set Width to 5000 and click "Generate model".
- Expect: an error at the Width field saying it is outside the plausible range for a table
  (0.4-3.5 m). No model is generated, and the button is still enabled.

T3 - Generate a table
- Set Width back to 140 and click "Generate model".
- Expect: the steps go through Queued, Building in Blender, Validating, Done (some may be
  too quick to see). Then a green "validated" badge, size 1.4 x 0.8 x 0.75 m, and "All
  validation checks passed."
- Expect: a 3D table is visible, not blank. Drag it: it rotates.
- Expect: there are "Download OBJ", "Download FBX", "Download GLB" and "Validation report"
  links.

T4 - Error after a successful model
- Without reloading, set Width to 5000 and click "Generate model".
- Expect: the Width error appears, and the button returns to an enabled "Generate model".
- Wait 5 seconds and note the exact button text, whether it is enabled, and what the step
  list on the right shows. The previous model should still be there, marked "validated".
- If the button is enabled, set Width to 120, generate, and expect a validated table 1.2 m
  wide. If it is not, mark FAIL.
- Reload the page before T5.

T5 - Armchair with turned legs
- Choose category "chair". Expect: dimensions change to 45 / 50 / 85 and a Variant field
  appears.
- Choose variant "armchair", leg style "turned", material "walnut". Tick "Custom color".
  Click "Generate model".
- Expect: "validated", the text mentions "armchair" and "turned legs", and the 3D model has
  two armrests, a backrest and round, shaped front legs. The back legs are square by design.

T6 - Shelf
- Choose category "shelf". Expect: the Leg style and Variant fields disappear, and a Shelves
  field appears with 4.
- Set Shelves to 6 and click "Generate model".
- Expect: "validated", size 0.8 x 0.3 x 1.8 m, and a shelving unit in the 3D view.

T7 - Unit conversion (do not generate)
- Choose category "table", then change the unit from cm to in.
- Expect: 55.12 / 31.5 / 29.53, and the range hints next to the fields are also in inches.
- Change the unit to mm. Expect about 1400 / 800 / 750 (a difference under 1 is rounding).

T8 - Report
- Generate nothing. Open the "Validation report" link of the shelf from T6.
- Expect: JSON with "status": "pass" and 11 entries in "checks", all with "passed": true.

Finally, check the browser console for errors if you can. Then answer with:
1. A table: test, PASS / FAIL / NOT RUN, what you saw.
2. For each FAIL: steps to reproduce, expected, actual.
3. Anything confusing or visually broken, listed separately from the failures.
```
