/** Choosing people in forms. Long lists are searched on the server (searchSelect and peoplePicker in ui.js). */
import { api } from '../api.js'
import { auth } from '../auth.js'
import { peoplePicker, searchSelect } from '../ui.js'

/** Everyone who works here now (names only): { items, total } of the first matches. */
export const colleagues = (search = '') => api.get('/relations/colleagues', { q: search })
/** The people you may see who work here now: your reporting line, or everyone for HR. */
export const team = (search = '') => (auth.can('employees') ? api.get('/employees', { working: true, page_size: 100, sort: 'name', search }) : colleagues(search))
export const person = (p) => ({ value: p.id, label: p.employee_code ? `${p.full_name} (${p.employee_code})` : p.full_name })

const without = (skip) => (r) => {
  const items = r.items.filter((p) => !skip(p))
  return { items, total: r.total - (r.items.length - items.length) }
}

/**
 * One person in a <select>:
 *   const who = await choosePerson({ keep: [{ value: '', label: 'None' }], current: e.manager })
 *   field({ type: 'select', name: 'manager_id', options: who.options }) ... who.bind($('[name=manager_id]', form))
 * keep: options that are always there. current: the person chosen now. skip(p): leave someone out. pick: false = searching does not select the first match.
 */
export async function choosePerson({ load = team, option = person, keep = [], current = null, skip = () => false, pick = true } = {}) {
  const tidy = without(skip)
  const first = tidy(await load(''))
  const fixed = [...keep, ...(current ? [option(current)] : [])]
  const shown = first.items.map(option)
  return {
    options: [...fixed.filter((k) => !shown.some((s) => String(s.value) === String(k.value))), ...shown],
    bind: (select) => searchSelect(select, { first, load: async (q) => tidy(await load(q)), option, keep: fixed, pick }),
  }
}

/** Several people as checkboxes: const p = choosePeople(el, { name: 'emps', legend: 'Employees' }); p.values() -> ids */
export function choosePeople(container, { name, legend, load = team, skip = () => false, hint = (p) => p.department?.name || p.department || p.employee_code, required = false }) {
  const tidy = without(skip)
  const people = peoplePicker(container, { name, legend, required, load: async (q) => {
    const r = tidy(await load(q))
    return { total: r.total, items: r.items.map((p) => ({ value: p.id, label: p.full_name, hint: hint(p) })) }
  } })
  return { values: () => people.values().map(Number) }
}
