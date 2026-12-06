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

    <form class="filter-bar actor-bar" @submit.prevent="reload">
      <label class="filter-item">
        <span>当前操作人</span>
        <input v-model="operator" data-testid="operator" placeholder="办理人姓名" />
      </label>
      <label class="filter-item">
        <span>操作角色</span>
        <select v-model="role" data-testid="role">
          <option value="">经办</option>
          <option value="财务">财务</option>
        </select>
      </label>
      <span class="hint-text">经办权限与财务确认权限分别核对，动作会带入当前操作人。</span>
    </form>

    <form
      v-if="meta.extra === 'handover' || meta.extra === 'writeoff' || meta.extra === 'requisition'"
      class="filter-bar"
      @submit.prevent="loadReceipt"
    >
      <label class="filter-item">
        <span>{{ meta.extra === 'writeoff' ? '按交接回执查核销' : '按修复单查回执' }}</span>
        <input
          v-model="receiptRepairId"
          data-testid="receipt-repair"
          :placeholder="meta.extra === 'writeoff' ? '交接回执号，例如 HQ-2026-001' : '修复单号，例如 4'"
        />
      </label>
      <button class="btn" data-testid="receipt-query" type="submit">查询</button>
    </form>
    <div v-if="receiptView" class="receipt-panel" data-testid="receipt-panel">
      <strong>{{ receiptView.title }}</strong>
      <span class="hint-text">{{ receiptView.text }}</span>
      <button class="btn ghost" type="button" @click="receiptView = null">关闭</button>
    </div>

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
          <td v-for="column in meta.fields" :key="column">{{ formatCell(row[column]) }}</td>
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
          <textarea
            v-if="meta.extra === 'handover' && listFields.includes(field)"
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            rows="2"
            placeholder="多项用顿号或逗号分隔"
          />
          <input v-else v-model="createValues[field]" :data-testid="`create-${field}`" :required="requiredFields.includes(field)" />
        </label>
        <label v-if="meta.extra" class="create-field">
          <span>交接/领用说明</span>
          <input v-model="createValues['交接说明']" data-testid="create-remark" placeholder="可填写交接或领用背景" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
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
} from '@/api/backend-service'
import { fetchJson } from '@/api/client'
import type { EntryRow } from '@/data/types'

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
const operator = ref('')
const role = ref('')
const receiptRepairId = ref('')
const receiptView = ref<{ title: string; text: string } | null>(null)
const listFields: string[] = ['已完成工作', '剩余工序']
const requiredFields: string[] = meta.extra === 'handover'
  ? ['修复单号', '接手人']
  : meta.extra === 'requisition'
    ? ['修复单号', '经办人', '材料名称', '申请金额']
    : meta.extra === 'writeoff'
      ? ['领用单号', '经办人']
      : (meta.required ?? meta.fields.slice(0, 3))
const createsAmount = meta.extra === 'requisition' || meta.extra === 'writeoff'

function formatCell(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) {
    return value
      .map((item) => (typeof item === 'object' && item !== null
        ? (item as Record<string, unknown>)['明细编号'] ?? (item as Record<string, unknown>)['金额'] ?? JSON.stringify(item)
        : String(item)))
      .join('、') || '—'
  }
  return String(value)
}
const confirmStatus = meta.statuses.includes('已确认')
  ? '已确认'
  : meta.extra === 'handover'
    ? '已生效'
    : meta.extra === 'writeoff'
      ? '已扣款'
      : meta.statuses[meta.statuses.length - 1]
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === confirmStatus).length,
  },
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
  // 交接单登记按修复单发起：操作人即原经办人，预先带入。
  if (meta.extra === 'handover' && operator.value) {
    createValues.value['原经办人'] = operator.value
  }
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const values: Record<string, unknown> = { ...createValues.value }
    if (meta.extra === 'handover') {
      for (const field of listFields) {
        values[field] = splitList(createValues.value[field] ?? '')
      }
    }
    if (meta.extra === 'writeoff') {
      values['操作人'] = operator.value
      values['操作角色'] = role.value || '财务'
    }
    if (meta.extra === 'requisition' || meta.extra === 'handover') {
      values['操作人'] = operator.value
    }
    const result = await createEntry(meta.key, values, {
      operator: operator.value,
      role: role.value || undefined,
    })
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function splitList(text: string): string[] {
  return text
    .split(/[，,、;；\n]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    let amount: number | string | undefined
    if (action === '实领确认' || action === '待领确认') {
      const input = window.prompt(`确认「${action}」的实领金额（元）`)
      if (input === null) return
      amount = input
    }
    const result = await applyAction(meta.key, Number(row.id), action, {
      operator: operator.value,
      role: role.value || undefined,
      amount,
    })
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function loadReceipt() {
  if (meta.extra === 'requisition') {
    await loadMaterials()
    return
  }
  errorMessage.value = ''
  receiptView.value = null
  try {
    if (meta.extra === 'writeoff') {
      const payload = await fetchJson<Record<string, unknown>>(
        `/api/material/writeoff/receipt/${encodeURIComponent(receiptRepairId.value.trim())}`,
      )
      receiptView.value = {
        title: `交接回执 ${payload['交接回执号']}：实际领用合计 ${payload['实际领用合计']} 元`,
        text: `原经办人 ${payload['原经办人']}，接手人 ${payload['接手人']}；可受理明细 ${JSON.stringify(payload['可受理核销明细'])}；待领项 ${JSON.stringify(payload['待领项'])}`,
      }
      return
    }
    const payload = await fetchJson<Record<string, unknown>>(
      `/api/repair/${encodeURIComponent(receiptRepairId.value.trim())}/handover-receipt`,
    )
    receiptView.value = {
      title: `修复单 ${payload['修复单号']}：${payload['已生效'] ? `交接回执 ${payload['回执号']}` : '交接尚未生效'}`,
      text: JSON.stringify(payload['交接单']),
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执读取失败'
  }
}

async function loadMaterials() {
  if (meta.extra !== 'requisition') return
  const id = receiptRepairId.value.trim()
  if (!id) return
  errorMessage.value = ''
  try {
    const payload = await fetchJson<Record<string, unknown>>(`/api/material/${encodeURIComponent(id)}/balance`)
    receiptView.value = {
      title: `领用单 ${payload['领用单号']}：余量 ${payload['余量']} 元`,
      text: `实领 ${payload['实领金额']} 元，待领确认人 ${payload['待领确认人'] || '—'}；${JSON.stringify(payload['实领明细'])}`,
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '余量读取失败'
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
</script>
