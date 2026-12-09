/** Biometric management (3.2): CSV/Excel punch import with column mapping, ZKTeco pull, device ID mapping. */
import { api, upload } from '../../api.js'
import { $, debounce, formData, html, on, render } from '../../dom.js'
import { alertBox, btn, DataTable, field, filePicker, ico, openModal, scrollBox, setFieldErrors, tabs, toast, withBusy } from '../../ui.js'
import { heading } from './common.js'

export async function biometricPage(main) {
  render(main, html`${heading('Biometric data', 'Import punches from device exports, or pull them from a ZKTeco device.', '', '#/attendance-payroll/biometric')}<div data-tabs></div>`)
  tabs($('[data-tabs]', main), { tabs: [{ id: 'import', label: 'Import punches', icon: 'file-up' }, { id: 'map', label: 'Device IDs', icon: 'fingerprint' }],
    onChange: (id, panel) => (id === 'import' ? importTab(panel) : mappingTab(panel)) })
}

async function importTab(panel) {
  render(panel, html`<div class="split"><section class="card"><div class="card-header"><div><h2 class="card-title">1. Choose the export</h2>
      <p class="card-desc">CSV or Excel from the attendance software: one row per punch.</p></div></div>
      <div class="card-body stack"><div data-picker></div>${btn('Read file', { icon: 'scan-text', attrs: 'data-read' })}<div data-map></div><div data-result aria-live="polite"></div></div></section>
    <section class="card"><div class="card-header"><h2 class="card-title">${ico('fingerprint')} ZKTeco device</h2></div><div class="card-body" data-device></div></section></div>`)
  const picker = filePicker($('[data-picker]', panel), { accept: ['csv', 'xlsx', 'txt'], label: 'Choose a punch file' })
  let file = null
  $('[data-read]', panel).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    file = picker.files()[0]
    if (!file) return render($('[data-result]', panel), alertBox('error', 'Choose a CSV or Excel file first'))
    const fd = new FormData()
    fd.append('file', file)
    try {
      const p = await upload('/attendance/import/preview', fd)
      const opt = (sel) => [{ value: '', label: '— not in file —' }, ...p.headers.map((h) => ({ value: h, label: h }))].map((o) => ({ ...o, selected: o.value === sel }))
      render($('[data-map]', panel), html`<form class="stack" novalidate data-map-form><h3 class="card-title">2. Match the columns (${p.rows} rows)</h3>
        <div class="map-grid">${field({ label: 'Employee column', name: 'id_column', type: 'select', value: p.suggested.id_column ?? '', options: opt() })}
          ${field({ label: 'The column holds', name: 'id_type', type: 'select', value: p.suggested.id_type, options: [{ value: 'employee_code', label: 'Employee code' }, { value: 'biometric_id', label: 'Device user ID' }] })}
          ${field({ label: 'Date and time column', name: 'datetime_column', type: 'select', value: p.suggested.datetime_column ?? '', options: opt() })}
          <div class="stack-sm">${field({ label: 'or Date column', name: 'date_column', type: 'select', value: p.suggested.date_column ?? '', options: opt() })}
          ${field({ label: '+ Time column', name: 'time_column', type: 'select', value: p.suggested.time_column ?? '', options: opt() })}</div></div>
        <div class="table-scroll" ${scrollBox('File preview')}><table class="table"><caption class="sr-only">File preview</caption><thead><tr>${p.headers.map((h) => html`<th scope="col">${h}</th>`)}</tr></thead>
          <tbody>${p.sample.map((r) => html`<tr>${r.map((c) => html`<td>${c}</td>`)}</tr>`)}</tbody></table></div>
        <div>${btn('Import punches', { type: 'submit', icon: 'cloud-upload' })}</div></form>`)
      const form = $('[data-map-form]', panel)
      form.addEventListener('submit', (ev) => {
        ev.preventDefault()
        const m = formData(form)
        if (!m.id_column || !(m.datetime_column || (m.date_column && m.time_column))) return setFieldErrors(form, { id_column: m.id_column ? '' : 'Choose the employee column', datetime_column: 'Choose a date-time column, or date and time columns' })
        const body = new FormData()
        body.append('file', file)
        body.append('mapping', JSON.stringify(Object.fromEntries(Object.entries(m).map(([k, v]) => [k, v || null]))))
        withBusy($('button[type=submit]', form), async () => {
          try { showResult(panel, await upload('/attendance/import', body)) } catch (err) { render($('[data-result]', panel), alertBox('error', 'Import failed', err.message)) }
        })
      })
    } catch (err) { render($('[data-result]', panel), alertBox('error', 'Could not read the file', err.message)) }
  }))
  const dev = await api.get('/attendance/device').catch(() => ({ configured: false }))
  render($('[data-device]', panel), dev.configured ? html`<p class="text-sm mb-4">Device at <span class="mono">${dev.ip}</span>. Pulls the last 45 days of logs and matches device user IDs.</p>
      ${btn('Pull from device', { icon: 'refresh-cw', attrs: 'data-pull' })}`
    : alertBox('info', 'No device configured', 'Set ZK_DEVICE_IP (and ZK_DEVICE_PORT, ZK_DEVICE_PASSWORD) in .env to pull punches straight from a ZKTeco device. CSV/Excel import always works.'))
  $('[data-pull]', panel)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    try { showResult(panel, await api.post('/attendance/device/pull', {})) } catch (err) { render($('[data-result]', panel), alertBox('error', 'Device pull failed', err.message)) }
  }))
}

function showResult(panel, r) {
  render($('[data-result]', panel), html`${alertBox(r.created ? 'success' : 'warning', `${r.created} punches imported, ${r.duplicates} duplicates skipped`,
    r.processed ? `Attendance processed for ${r.processed.employees} employee(s).` : '')}
    ${r.unknown_count ? alertBox('warning', `${r.unknown_count} unknown ID(s)`, `Not matched: ${r.unknown_ids.join(', ')}. Map them on the Device IDs tab.`) : ''}
    ${r.errors.length ? alertBox('error', `${r.errors.length} row(s) skipped`, html`<ul class="reasons">${r.errors.map((x) => html`<li>Row ${x.row}: ${x.error}</li>`)}</ul>`) : ''}`)
  if (r.created) toast.success('Punches imported')
}

function mappingTab(panel) {
  render(panel, html`<div class="toolbar mb-4"><label class="sr-only" for="map-q">Search</label><input class="input" type="search" id="map-q" data-q placeholder="Name, code or device ID…"></div><div data-table></div>`)
  const table = new DataTable($('[data-table]', panel), { caption: 'Device ID mapping', pageSize: 20,
    fetch: async (p) => {
      const r = await api.get('/attendance/profiles', { ...p, search: $('[data-q]', panel).value.trim() })
      return { ...r, items: r.items.map((x) => ({ ...x, id: x.employee.id, name: x.employee.full_name, code: x.employee.employee_code })) }
    },
    columns: [{ key: 'name', header: 'Employee', render: (r) => html`<span class="bold">${r.name}</span><p class="muted text-xs">${r.code}</p>` },
      { key: 'biometric_id', header: 'Device ID', render: (r) => r.biometric_id || html`<span class="muted">Not mapped</span>` },
      { key: 'uan', header: 'UAN', render: (r) => r.uan || html`<span class="text-danger text-xs">Missing</span>` },
      { key: 'esic_number', header: 'ESIC IP no.', render: (r) => r.esic_number || '—' },
      { key: 'pt_state', header: 'PT state', render: (r) => r.pt_state || html`<span class="muted">${r.site_state || 'Default'}</span>` },
      { key: 'id', header: '', render: (r) => btn(`Edit ${r.name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${r.id}"` }) }] })
  $('[data-q]', panel).addEventListener('input', debounce(() => table.load({ resetPage: true }), 300))
  on(panel, 'click', '[data-edit]', async (e, b) => {
    let p
    try { p = await api.get(`/attendance/profiles/${b.dataset.edit}`) } catch (err) { return toast.error('Not available', err.message) }
    p = { ...p, id: p.employee.id, name: p.employee.full_name }
    const m = openModal({ title: `Payroll IDs: ${p.name}`, size: 'sm', description: 'Opening this is recorded in the audit log.', body: html`<form class="stack" novalidate data-p>
      ${field({ label: 'Device user ID', name: 'biometric_id', value: p.biometric_id })}${field({ label: 'UAN (12 digits)', name: 'uan', value: p.uan, attrs: 'inputmode="numeric" maxlength="12"' })}
      ${field({ label: 'ESIC IP number', name: 'esic_number', value: p.esic_number, attrs: 'inputmode="numeric" maxlength="17"' })}
      ${field({ label: 'PT state', name: 'pt_state', value: p.pt_state, hint: `Blank = site state (${p.site_state || 'none'}), else the default state.` })}
      <label class="check-inline"><input type="checkbox" class="checkbox" name="pf_applicable" ${p.pf_applicable ? 'checked' : ''}> PF applies</label></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
      const form = $('[data-p]', m.el)
      const v = formData(form)
      try { await api.put(`/attendance/profiles/${p.id}`, { biometric_id: v.biometric_id || null, uan: v.uan || null, esic_number: v.esic_number || null, pt_state: v.pt_state || null, pf_applicable: form.elements.pf_applicable.checked }); m.close(); toast.success('Saved'); table.load() } catch (err) { setFieldErrors(form, { ...err.fields, biometric_id: err.fields?.biometric_id || err.message }) }
    }))
  })
}
