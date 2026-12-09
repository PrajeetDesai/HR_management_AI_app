/** Contractor documents (7.5): upload, track expiry. HR is notified 30 days before a document expires. */
import { api, download, upload } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import { alertBox, badge, btn, confirmDialog, emptyState, field, filePicker, ico, openDrawer, setFieldErrors, skeletonRows, toast, withBusy } from '../../ui.js'
import { X, can, heading } from './common.js'

const STATE = { valid: ['Valid', 'success'], expiring: ['Expiring', 'warning'], expired: ['Expired', 'danger'], none: ['No expiry', 'secondary'] }

export async function contractorsPage(main) {
  const edit = can('update')
  render(main, html`${heading('Contractor documents', 'Licences, agreements and insurance. HR is notified 30 days before a document expires.',
    edit ? btn('Add contractor', { icon: 'plus', attrs: 'data-new' }) : '', '#/compliance-exit/contractors')}<div data-root>${skeletonRows(4)}</div>`)
  const root = $('[data-root]', main)
  let data = { items: [], doc_types: {} }
  const load = async () => {
    try { data = await api.get(`${X}/contractors`) } catch (err) { return render(root, alertBox('error', err.message)) }
    const bad = data.items.filter((c) => c.is_active).reduce((n, c) => n + c.expired + c.expiring, 0)
    render(root, data.items.length ? html`<div class="stack">${bad ? alertBox('warning', `${bad} document(s) expired or expiring within 30 days`) : ''}${data.items.map((c) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">${ico('hard-hat')} ${c.name} ${c.is_active ? '' : badge('Inactive', 'secondary')}</h2>
        <p class="card-desc">${[c.service, c.contact_name, c.contact_phone, c.contact_email].filter(Boolean).join(' · ')}</p></div>
        ${edit ? html`<span class="toolbar">${btn('Edit', { variant: 'ghost', size: 'sm', icon: 'pencil', attrs: `data-edit="${c.id}"` })}${btn(`Upload document for ${c.name}`, { variant: 'outline', size: 'sm', icon: 'file-up', attrs: `data-up="${c.id}"` })}</span>` : ''}</div>
      <div class="card-body">${c.documents.length ? html`<ul class="list-divided">${c.documents.map((d) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${d.doc_label}${d.reference ? html` <span class="mono muted">${d.reference}</span>` : ''}</p>
          <p class="muted text-xs">${d.expiry_date ? `Expires ${formatDate(d.expiry_date)} (${d.days_left < 0 ? `${-d.days_left} days ago` : `in ${d.days_left} days`})` : 'Does not expire'}${d.notified ? ' · HR notified' : ''}</p></div>
          ${badge(...STATE[d.state], { dot: true })}${d.filename ? btn(`Download ${d.filename}`, { variant: 'ghost', size: 'sm', icon: 'download', iconOnly: true, attrs: html`data-dl="${d.id}" data-name="${d.filename}"` }) : ''}
          ${can('delete') ? btn(`Delete ${d.doc_label}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: `data-del="${d.id}"` }) : ''}</li>`)}</ul>` : html`<p class="muted text-sm">No documents yet.</p>`}</div></section>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'hard-hat', title: 'No contractors', description: 'Add a contractor, then upload its documents.' })}</div>`)
  }
  const find = (id) => data.items.find((c) => String(c.id) === id)
  $('[data-new]', main)?.addEventListener('click', () => form(null, load))
  on(root, 'click', '[data-edit]', (e, b) => form(find(b.dataset.edit), load))
  on(root, 'click', '[data-up]', (e, b) => uploadForm(find(b.dataset.up), data.doc_types, load))
  on(root, 'click', '[data-dl]', (e, b) => download(`${X}/contractor-documents/${b.dataset.dl}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
  on(root, 'click', '[data-del]', async (e, b) => {
    if (!await confirmDialog({ title: 'Delete this document?', description: 'The file is removed permanently.', confirmLabel: 'Delete', danger: true })) return
    try { await api.delete(`${X}/contractor-documents/${b.dataset.del}`); toast.success('Document deleted'); load() } catch (err) { toast.error('Not deleted', err.message) }
  })
  load()
}

function form(c, done) {
  const d = openDrawer({ title: c ? 'Edit contractor' : 'Add contractor', body: html`<form id="con-form" class="stack" novalidate>${field({ label: 'Name', name: 'name', value: c?.name, required: true })}${field({ label: 'Service', name: 'service', value: c?.service })}
    ${field({ label: 'Contact person', name: 'contact_name', value: c?.contact_name })}<div class="grid-2">${field({ label: 'Email', name: 'contact_email', type: 'email', value: c?.contact_email })}${field({ label: 'Phone', name: 'contact_phone', value: c?.contact_phone })}</div>
    <label class="check-inline"><input type="checkbox" class="checkbox" name="is_active" ${!c || c.is_active ? 'checked' : ''}> Active (expiry alerts on)</label><div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="con-form"' })}` })
  const f = $('#con-form', d.body)
  f.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(f)
    if (!v.name) return setFieldErrors(f, { name: 'Enter the name' })
    const body = { name: v.name, service: v.service || '', contact_name: v.contact_name || '', contact_email: v.contact_email || '', contact_phone: v.contact_phone || '', is_active: f.elements.is_active.checked }
    withBusy($('button[type=submit]', d.el), async () => {
      try { c ? await api.put(`${X}/contractors/${c.id}`, body) : await api.post(`${X}/contractors`, body); d.close(); toast.success('Contractor saved'); done() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
    })
  })
}

function uploadForm(c, types, done) {
  const d = openDrawer({ title: 'Upload document', description: c.name, body: html`<form id="cd-form" class="stack" novalidate>${field({ label: 'Document type', name: 'doc_type', type: 'select', options: Object.entries(types).map(([value, label]) => ({ value, label })) })}
    ${field({ label: 'Reference number', name: 'reference' })}<div class="grid-2">${field({ label: 'Issue date', name: 'issue_date', type: 'date' })}${field({ label: 'Expiry date', name: 'expiry_date', type: 'date', hint: 'Leave blank if it does not expire' })}</div>
    <div data-file></div><div data-error></div></form>`, footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Upload', { type: 'submit', icon: 'cloud-upload', attrs: 'form="cd-form"' })}` })
  const f = $('#cd-form', d.body)
  const picker = filePicker($('[data-file]', f), { accept: ['pdf', 'png', 'jpg', 'jpeg', 'docx'], label: 'Choose the file' })
  f.addEventListener('submit', (e) => {
    e.preventDefault()
    const file = picker.files()[0]
    if (!file) return render($('[data-error]', f), alertBox('error', 'Choose a file'))
    const v = formData(f)
    const fd = new FormData()
    for (const k of ['doc_type', 'reference', 'issue_date', 'expiry_date']) if (v[k]) fd.append(k, v[k])
    fd.append('file', file)
    withBusy($('button[type=submit]', d.el), async () => {
      try { await upload(`${X}/contractors/${c.id}/documents`, fd); d.close(); toast.success('Document uploaded'); done() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not uploaded', err.message)) }
    })
  })
}
