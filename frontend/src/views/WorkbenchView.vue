<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-for="query in meta.rowQueries || []"
              :key="query.label"
              class="link"
              type="button"
              :data-testid="`query-${row.id}-${query.label}`"
              @click="fetchRowQuery(query.endpoint, row[query.param])"
            >
              {{ query.label }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="pendingAction" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitActionInput">
        <h3>{{ pendingAction.action }}：{{ pendingAction.row[meta.fields[1]] ?? '' }}</h3>
        <p class="page-desc">
          按样本编号和检测项目办理，补录的字段会写入本行，处置记载据此落到实际经办。
        </p>        <label v-for="field in pendingAction.input.fields" :key="field" class="create-field">
          <span>{{ pendingAction.input.labels?.[field] || field }}</span>
          <input
            v-model="actionValues[field]"
            :data-testid="`action-input-${field}`"
            :required="field !== '处置日期' && field !== '处置方式'"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pendingAction = null">取消</button>
          <button class="btn primary" data-testid="submit-action-input" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : `确认${pendingAction.action}` }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="actionMessage" class="ok-text" data-testid="action-message">{{ actionMessage }}</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="crossLinks.length || crossResult" class="cross-module">
      <h3>跨模块联动</h3>
      <div v-if="crossLinks.length" class="cross-grid">
        <article v-for="link in crossLinks" :key="link.label" class="cross-card">
          <h4>{{ link.label }}</h4>
          <button class="btn small" data-testid="cross-fetch" type="button" @click="fetchCrossData(link.endpoint)">
            加载数据
          </button>
        </article>
      </div>
      <pre v-if="crossResult" class="cross-result" data-testid="cross-result">{{ formattedResult }}</pre>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  updateEntry,
  CROSS_MODULE_MAP,
} from '@/api/backend-service'
import type { ActionInput, EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const pendingAction = ref<{ action: string; row: EntryRow; input: ActionInput } | null>(null)
const actionValues = ref<Record<string, string>>({})
const actionMessage = ref('')
const pendingCount = computed(() => {
  const status = meta.metricStatuses?.[0] ?? meta.statuses[1]
  return rows.value.filter((row) => String(row.status) === status).length
})
const doneCount = computed(() => {
  const fallback = meta.statuses.includes('已确认')
    ? '已确认'
    : meta.statuses[meta.statuses.length - 1]
  const status = meta.metricStatuses?.[1] ?? fallback
  return rows.value.filter((row) => String(row.status) === status).length
})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: pendingCount.value },
  { label: meta.metrics[2], value: doneCount.value },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  const input = meta.actionInputs?.[action]
  if (input) {
    // 输入型动作先把交接单和经办字段补进本行，再走原动作入口。
    actionValues.value = { ...(input.defaults || {}) }
    for (const field of input.fields) {
      if (row[field] !== undefined && row[field] !== null) {
        actionValues.value[field] = String(row[field])
      }
    }
    pendingAction.value = { action, row, input }
    return
  }
  await applyActionNow(action, row, {})
}

function cancelActionInput() {
  pendingAction.value = null
}

async function submitActionInput() {
  if (!pendingAction.value) return
  const { action, row } = pendingAction.value
  await applyActionNow(action, row, { ...actionValues.value })
  if (!errorMessage.value) pendingAction.value = null
}

async function applyActionNow(action: string, row: EntryRow, values: Record<string, string>) {
  creating.value = true
  errorMessage.value = ''
  try {
    if (Object.keys(values).length) {
      // 先按原入口把实际经办和交接单号补到本行，再走同一个动作入口。
      const saved = await updateEntry(meta.key, Number(row.id), values)
      if (!saved.ok) throw new Error(saved.message)
    }
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    actionMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    creating.value = false
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)

// ---- 跨模块联动 ----
import { request } from '@/api/client'

const crossLinks = [
  ...(CROSS_MODULE_MAP[props.moduleKey] || []),
  ...(meta.extraLinks || []),
]
const crossResult = ref<Record<string, unknown> | null>(null)

const formattedResult = computed(() => {
  if (!crossResult.value) return ''
  return JSON.stringify(crossResult.value, null, 2)
})

async function fetchRowQuery(endpoint: string, value: string | number | boolean) {
  if (!value) {
    errorMessage.value = '本行缺少编号，无法回看样本归属'
    return
  }
  await fetchCrossData(`${endpoint}/${value}`)
}

async function fetchCrossData(endpoint: string) {
  errorMessage.value = ''
  try {
    const id = rows.value.length > 0 ? String(rows.value[0].id) : '1'
    let url = `/api/business/${endpoint}`
    const fixed = endpoint.includes('dashboard') || endpoint.includes('freeze')
      || endpoint.includes('hold-plan') || endpoint.includes('/')
    if (!fixed) {
      url = `${url}/${id}`
    }
    const response = await request(url)
    if (!response.ok) throw new Error('跨模块数据加载失败')
    crossResult.value = await response.json()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '跨模块查询失败'
  }
}
</script>
