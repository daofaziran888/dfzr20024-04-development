<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-if="meta.key !== 'acid_disposal'"
          class="btn primary"
          data-testid="open-create"
          type="button"
          @click="openCreate"
        >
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

    <div v-if="isPaperTest" class="filter-bar acid-eligible-bar">
      <button class="btn" data-testid="load-acid-eligible" type="button" @click="loadEligible">
        加载可处置页（pH<4.0）
      </button>
      <span class="page-desc">
        仅已确认检测页；pH 恰为4.0为边界，不进入严重酸化派单。
      </span>
    </div>
    <div v-if="eligiblePages.length" class="table-scroll acid-eligible-table">
      <table class="data-table">
        <thead>
          <tr><th>检测记录</th><th>古籍编号</th><th>页号</th><th>页段</th><th>pH值</th><th>严重酸化</th><th>已派工</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="page in eligiblePages" :key="page.检测记录" :data-testid="`eligible-${page.检测记录}`">
            <td>#{{ page.检测记录 }}</td>
            <td>{{ page.古籍编号 }}</td>
            <td>{{ page.页号 }}</td>
            <td>{{ page.页段 }}</td>
            <td>{{ page.pH值 }}</td>
            <td>{{ page.严重酸化 ? '是' : '否' }}</td>
            <td>{{ page.已派工 ? '是' : '否' }}</td>
            <td class="row-actions">
              <button
                class="link"
                type="button"
                :data-testid="`issue-selected-${page.检测记录}`"
                :disabled="page.已派工 || issuing === page.检测记录"
                @click="issueAcidPage(page)"
              >
                {{ page.已派工 ? '已有处置单' : '签发处置单' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="acidReceipt" class="acid-receipt" data-testid="acid-receipt" role="status">{{ acidReceipt }}</p>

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
              v-if="isPaperTest && isSevereAcid(row)"
              class="link"
              type="button"
              :data-testid="`acid-issue-${row.id}`"
              :disabled="issuing === row.id"
              @click="issueAcid(row)"
            >
              安排酸化处置
            </button>
            <button
              v-if="isRestore"
              class="link"
              type="button"
              :data-testid="`acid-claim-${row.id}`"
              @click="openAcidClaim(row)"
            >
              领取酸化处置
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

    <div v-if="showAcidClaim" class="modal-backdrop" data-testid="acid-claim-modal">
      <form class="modal" @submit.prevent="submitAcidClaim('领取任务')">
        <h3>{{ meta.key === 'acid_disposal' ? '处置单领取 / 开工 / 签收' : '修复工序：按酸化处置单领取' }}</h3>
        <p class="page-desc">
          处置单 {{ acidClaim.酸化处置单号 }}；领取时原检测号会关联到适用处理标准与页次。
        </p>
        <p v-if="acidClaimRow" class="page-desc acid-hint">
          当前状态：{{ acidClaimRow.status }}；页号清单：{{ acidClaimRow['页号清单'] ?? acidClaim.页号 }}；
          复核：{{ acidClaimRow['复核状态'] ?? '无' }}
        </p>
        <label class="create-field">
          <span>酸化处置单号</span>
          <input v-model="acidClaim.酸化处置单号" data-testid="acid-order-no" :required="meta.key !== 'acid_disposal'" />
        </label>
        <label class="create-field">
          <span>页号 / 签收页号</span>
          <input v-model="acidClaim.页号" data-testid="acid-page" required />
        </label>
        <label class="create-field">
          <span>经办人 / 修复师</span>
          <input v-model="acidClaim.修复师" data-testid="acid-operator" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showAcidClaim = false">取消</button>
          <button
            v-if="meta.key === 'acid_disposal'"
            class="btn"
            data-testid="acid-start-submit"
            type="button"
            @click="submitAcidClaim('开始处理')"
          >开始处理</button>
          <button
            v-if="meta.key === 'acid_disposal'"
            class="btn"
            data-testid="acid-claim-submit"
            type="button"
            @click="submitAcidClaim('领取任务')"
          >领取</button>
          <button
            class="btn primary"
            data-testid="acid-sign-submit"
            type="button"
            @click="submitAcidClaim('签收酸化处置')"
          >完成处理并签收</button>
        </div>
        <p v-if="acidReceipt" class="acid-receipt" role="status">{{ acidReceipt }}</p>
      </form>
    </div>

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
  issueAcidDisposal,
  listAcidEligible,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  type AcidEligiblePage,
} from '@/api/backend-service'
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
const isPaperTest = computed(() => props.moduleKey === 'paper_test')
const isRestore = computed(() => props.moduleKey === 'restore')
const issuing = ref<number | null>(null)
const showAcidClaim = ref(false)
const acidClaimRow = ref<EntryRow | null>(null)
const acidClaim = ref({ 酸化处置单号: '', 页号: '', 修复师: '' })
const acidReceipt = ref('')
const eligiblePages = ref<AcidEligiblePage[]>([])

async function loadEligible() {
  errorMessage.value = ''
  try {
    eligiblePages.value = await listAcidEligible(
      String(filters.value['古籍编号'] ?? '').trim() || undefined,
    )
    if (!eligiblePages.value.length) acidReceipt.value = '没有可纳入严重酸化处置的已确认检测页'
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '可处置页读取失败'
  }
}

async function issueAcidPage(page: AcidEligiblePage) {
  issuing.value = page.检测记录
  errorMessage.value = ''
  try {
    const result = await issueAcidDisposal({
      古籍编号: page.古籍编号,
      检测记录: page.检测记录,
    })
    acidReceipt.value = result.message
    if (!result.ok) throw new Error(result.message)
    await loadEligible()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '酸化处置单签发失败'
  } finally {
    issuing.value = null
  }
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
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
  try {
    // 处置单的领取/签收必须带页号，交给之后弹出的表单收集。
    if (meta.key === 'acid_disposal' && (action === '领取任务' || action === '完成处理')) {
      acidReceipt.value = ''
      acidClaimRow.value = row
      acidClaim.value = {
        酸化处置单号: String(row['处置单号'] ?? ''),
        页号: String(row['领取页号'] ?? row['页号'] ?? ''),
        修复师: '',
      }
      showAcidClaim.value = true
      return
    }
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

function isSevereAcid(row: EntryRow): boolean {
  const ph = Number(String(row['pH值'] ?? '').trim())
  return row.status === '已确认' && Number.isFinite(ph) && ph < 4.0
}

async function issueAcid(row: EntryRow) {
  issuing.value = Number(row.id)
  errorMessage.value = ''
  try {
    const result = await issueAcidDisposal({
      古籍编号: String(row['古籍编号'] ?? ''),
      检测记录: Number(row.id),
    })
    acidReceipt.value = result.message
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '酸化处置单签发失败'
  } finally {
    issuing.value = null
  }
}

function openAcidClaim(row: EntryRow) {
  acidReceipt.value = ''
  acidClaimRow.value = row
  const pages = String(row['页号清单'] ?? row['处理页次'] ?? '').split('、').filter(Boolean)
  acidClaim.value = {
    酸化处置单号: String(row['酸化处置单号'] ?? ''),
    页号: pages.length === 1 ? pages[0].replace(/第|页/g, '') : '',
    修复师: String(row['修复师'] ?? ''),
  }
  showAcidClaim.value = true
}

async function submitAcidClaim(action: '领取任务' | '开始处理' | '领取酸化处置' | '签收酸化处置') {
  const row = acidClaimRow.value
  if (!row) return
  errorMessage.value = ''
  try {
    if (meta.key === 'acid_disposal') {
      const values = action === '签收酸化处置'
        ? { 签收页号: acidClaim.value.页号, 经办人: acidClaim.value.修复师 }
        : { 经办人: acidClaim.value.修复师, 页号: acidClaim.value.页号 }
      const result = await applyAction('acid_disposal', Number(row.id), action, values)
      acidReceipt.value = result.message
      if (!result.ok) throw new Error(result.message)
    } else {
      const result = await applyAction('restore', Number(row.id), action, {
        酸化处置单号: acidClaim.value.酸化处置单号,
        页号: acidClaim.value.页号,
        签收页号: acidClaim.value.页号,
        修复师: acidClaim.value.修复师,
      })
      acidReceipt.value = result.message
      if (!result.ok) throw new Error(result.message)
    }
    showAcidClaim.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '酸化处置操作失败'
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
