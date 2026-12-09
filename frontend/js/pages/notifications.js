/** All notifications, with unread filter and mark-all-read. */
import { api } from '../api.js'
import { $, html, on, raw, render } from '../dom.js'
import { timeAgo } from '../format.js'
import { refreshCounts } from '../layout.js'
import { btn, ico, pagedList, pageHeader, toast } from '../ui.js'

const ICONS = { success: ['circle-check', 'tone-success'], warning: ['triangle-alert', 'tone-warning'], approval: ['clipboard-check', 'tone-primary'], info: ['info', 'tone-info'] }

export async function notificationsPage(main) {
  render(main, html`${pageHeader('Notifications', 'Updates about approvals, your account and HR announcements.', html`
      <label class="flex items-center gap-2"><input type="checkbox" role="switch" class="switch" data-unread> Unread only</label>
      ${btn('Mark all read', { variant: 'outline', icon: 'check-check', attrs: 'data-mark-all' })}`)}
    <div data-list></div>`)
  const box = $('[data-list]', main)
  const list = pagedList(box, {
    fetch: (p) => api.get('/notifications', { ...p, unread_only: $('[data-unread]', main).checked || undefined }),
    draw: (items) => html`<div class="card"><ul class="list-divided stagger">${items.map((n) => {
      const [ic, tone] = ICONS[n.category] || ICONS.info
      return html`<li><button type="button" class="notif-item ${n.is_read ? '' : 'unread'}" data-id="${n.id}" data-read="${String(n.is_read)}" data-link="${n.link || ''}">
        <span class="icon-tile ${tone}">${ico(ic)}</span>
        <span class="flex-1 min-w-0"><span class="notif-title block">${n.title}</span>${n.body ? html`<span class="block muted">${n.body}</span>` : ''}</span>
        <span class="muted text-xs">${timeAgo(n.created_at)}</span>${n.is_read ? '' : raw('<span class="unread-dot mt-2"></span><span class="sr-only">Unread</span>')}</button></li>`
    })}</ul></div>`,
    empty: { icon: 'bell-off', title: 'No notifications', description: "You're all caught up." }, skeletons: 4,
  })
  const markRead = async (ids) => {
    try { await api.post('/notifications/mark-read', ids ? { ids } : {}); refreshCounts(); return true } catch (err) { toast.error("Couldn't update your notifications", err.message) }
    return false
  }
  $('[data-unread]', main).addEventListener('change', () => list.load({ resetPage: true }))
  $('[data-mark-all]', main).addEventListener('click', async () => { if (await markRead()) list.load() })
  on(box, 'click', '[data-id]', async (e, b) => {
    if (b.dataset.read === 'false') await markRead([Number(b.dataset.id)])
    if (b.dataset.link) window.location.hash = `#${b.dataset.link}`
    else list.load()
  })
}
