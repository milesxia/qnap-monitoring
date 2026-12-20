<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatRelative } from '../../lib/format.js'
import { iconUrl, onIconError } from '../../lib/icons.js'
import { TEXT_ICON_COLORS, textIcon } from '../../lib/cardExtras.js'
import { ROLE_NAMES, useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'
import AutoCardsPanel from '../components/AutoCardsPanel.vue'
import IconPicker from '../components/IconPicker.vue'
import ImportDrawer from '../components/ImportDrawer.vue'

const UNGROUPED = '__ungrouped__'
const LIFECYCLE = { pending: ['warn', '待处理'], accepted: ['ok', '已添加'], ignored: ['muted', '已忽略'], suppressed: ['muted', '已屏蔽'] }

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const canOperate = computed(() => hasRole('operator'))
const importing = ref(false)
const tab = ref('cards')
const groups = ref([])
const cards = ref([])
const users = ref([])
const instances = ref([])
const loaded = ref(false)
const error = ref('')
const form = reactive({ open: false, card: null, candidate: null, title: '', group_id: '', internal_url: '', external_url: '', icon_ref: '', text_icon: '', text_color: TEXT_ICON_COLORS[0], hidden: false, restricted: false, allowed: [], instance_id: '', busy: false, error: '' })
const groupForm = reactive({ open: false, group: null, name: '', busy: false, error: '' })
const discovery = reactive({ items: [], filter: 'pending', loading: false, loaded: false, error: '', note: '' })

const sortedGroups = computed(() => [...groups.value].sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name)))
const sections = computed(() => {
  const byGroup = new Map(sortedGroups.value.map((group) => [group.group_id, []]))
  const loose = []
  for (const card of cards.value) (byGroup.get(card.group_id) || loose).push(card)
  const order = (items) => items.sort((a, b) => a.sort_order - b.sort_order || a.title.localeCompare(b.title))
  const result = sortedGroups.value.map((group) => ({ group, cards: order(byGroup.get(group.group_id)) }))
  if (loose.length) result.push({ group: { group_id: UNGROUPED, name: '未分组', visibility: true }, cards: order(loose) })
  return result
})
const restrictable = computed(() => users.value.filter((item) => item.role !== 'admin'))
const userName = computed(() => Object.fromEntries(users.value.map((item) => [item.id, item.username])))
const summary = computed(() => {
  if (!loaded.value) return '正在读取导航卡片…'
  const hidden = cards.value.filter((card) => card.hidden).length
  return `${cards.value.length} 张卡片，${groups.value.length} 个分组${hidden ? `，其中 ${hidden} 张已隐藏` : ''}。`
})

function allowedOf(card) {
  return card.settings?.allowed_user_ids || []
}

function accessLabel(card) {
  const allowed = allowedOf(card)
  if (!allowed.length) return ''
  const names = allowed.map((id) => userName.value[id] || `#${id}`)
  return names.length > 3 ? `仅 ${names.slice(0, 3).join('、')} 等 ${names.length} 人可见` : `仅 ${names.join('、')} 可见`
}

async function load() {
  try {
    const data = await apiGet(canOperate.value ? '/api/navigation?include_hidden=true' : '/api/navigation')
    groups.value = data.groups || []
    cards.value = data.cards || []
    error.value = ''
  } catch (failure) {
    error.value = failure.message
  } finally {
    loaded.value = true
  }
  if (isAdmin.value && !users.value.length) {
    try {
      users.value = (await apiGet('/api/users'))?.users || []
    } catch {
      users.value = []
    }
  }
  if (isAdmin.value && !instances.value.length) {
    try {
      instances.value = (await apiGet('/api/integrations/instances'))?.items || []
    } catch {
      instances.value = []
    }
  }
}

function openCard(card = null, candidate = null, groupId = '') {
  const allowed = card ? [...allowedOf(card)] : []
  Object.assign(form, {
    open: true, card, candidate, busy: false, error: '',
    title: card?.title || candidate?.title || candidate?.name || '',
    group_id: card?.group_id || groupId || '',
    internal_url: card?.internal_url || candidate?.suggested_internal_url || '',
    external_url: card?.external_url || candidate?.suggested_external_url || '',
    icon_ref: card?.icon_ref || candidate?.icon_ref || '',
    hidden: Boolean(card?.hidden),
    restricted: allowed.length > 0,
    allowed,
    instance_id: card?.settings?.integration_instance_id || '',
    text_icon: textIcon(card)?.text || '',
    text_color: textIcon(card)?.color || TEXT_ICON_COLORS[0],
  })
  if (candidate && !form.group_id && candidate.group_name) {
    form.group_id = groups.value.find((group) => group.name.toLowerCase() === candidate.group_name.toLowerCase())?.group_id || ''
  }
}

function toggleAllowed(id) {
  form.allowed = form.allowed.includes(id) ? form.allowed.filter((item) => item !== id) : [...form.allowed, id]
}

async function submitCard() {
  if (form.restricted && !form.allowed.length) {
    form.error = '请至少选择一个可以看到这张卡片的用户，或改为所有人可见。'
    return
  }
  form.busy = true
  form.error = ''
  const fields = {
    title: form.title.trim(),
    group_id: form.group_id || null,
    internal_url: form.internal_url.trim() || null,
    external_url: form.external_url.trim() || null,
    icon_ref: form.icon_ref || null,
    hidden: form.hidden,
  }
  // settings is replaced as a whole on update, so carry the existing keys.
  const settings = { ...(form.card?.settings || {}), allowed_user_ids: form.restricted ? form.allowed : [], integration_instance_id: form.instance_id || '' }
  const text = form.text_icon.trim()
  if (text) settings.text_icon = { text, color: form.text_color }
  else delete settings.text_icon
  try {
    if (form.card) {
      await apiRequest(`/api/navigation/cards/${form.card.card_id}`, { method: 'PATCH', body: { ...fields, settings, expected_updated_at: form.card.updated_at } })
    } else if (form.candidate) {
      const result = await apiPost(`/api/navigation/discovery-state/candidates/${form.candidate.candidate_id}/accept`, { ...fields, manual_lock: true })
      if ((form.restricted || form.instance_id || text) && result?.card) {
        await apiRequest(`/api/navigation/cards/${result.card.card_id}`, { method: 'PATCH', body: { settings: { ...(result.card.settings || {}), ...settings } } })
      }
      loadCandidates()
    } else {
      const order = cards.value.filter((card) => (card.group_id || '') === (form.group_id || '')).length * 10
      await apiPost('/api/navigation/cards', { ...fields, settings, sort_order: order })
    }
    notify(`已保存 ${fields.title}`, 'ok')
    form.open = false
    await load()
  } catch (failure) {
    form.error = failure.code === 'card_conflict' || failure.status === 409
      ? '这张卡片刚被其他人修改过，请关闭后刷新再编辑。'
      : failure.message
  } finally {
    form.busy = false
  }
}

async function deleteCard(card) {
  const ok = await confirmAction({ title: `删除卡片 ${card.title}？`, message: '只删除导航卡片，不会影响对应的容器或服务。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/navigation/cards/${card.card_id}`, { method: 'DELETE' })
    notify(`已删除 ${card.title}`, 'ok')
  } catch (failure) {
    notify(`删除失败：${failure.message}`, 'error')
  }
  await load()
}

async function toggleCardHidden(card) {
  try {
    await apiRequest(`/api/navigation/cards/${card.card_id}`, { method: 'PATCH', body: { hidden: !card.hidden, expected_updated_at: card.updated_at } })
  } catch (failure) {
    notify(`修改失败：${failure.message}`, 'error')
  }
  await load()
}

// Rewrites sort_order as 0, 10, 20 … so neighbours can always swap.
async function move(items, index, delta, path) {
  const target = index + delta
  if (target < 0 || target >= items.length) return
  const ordered = [...items]
  ;[ordered[index], ordered[target]] = [ordered[target], ordered[index]]
  try {
    for (const [position, item] of ordered.entries()) {
      if (item.sort_order !== position * 10) {
        await apiRequest(path(item), { method: 'PATCH', body: { sort_order: position * 10 } })
      }
    }
  } catch (failure) {
    notify(`调整顺序失败：${failure.message}`, 'error')
  }
  await load()
}

function moveCard(section, index, delta) {
  move(section.cards, index, delta, (card) => `/api/navigation/cards/${card.card_id}`)
}

function moveGroup(index, delta) {
  move(sortedGroups.value, index, delta, (group) => `/api/navigation/groups/${group.group_id}`)
}

function openGroup(group = null) {
  Object.assign(groupForm, { open: true, group, name: group?.name || '', busy: false, error: '' })
}

async function submitGroup() {
  groupForm.busy = true
  groupForm.error = ''
  try {
    if (groupForm.group) await apiRequest(`/api/navigation/groups/${groupForm.group.group_id}`, { method: 'PATCH', body: { name: groupForm.name.trim() } })
    else await apiPost('/api/navigation/groups', { name: groupForm.name.trim(), sort_order: groups.value.length * 10 })
    groupForm.open = false
    await load()
  } catch (failure) {
    groupForm.error = failure.code === 'group_name_conflict' ? '已经有同名的分组。' : failure.message
  } finally {
    groupForm.busy = false
  }
}

async function toggleGroupHidden(group) {
  try {
    await apiRequest(`/api/navigation/groups/${group.group_id}`, { method: 'PATCH', body: { visibility: !group.visibility } })
  } catch (failure) {
    notify(`修改失败：${failure.message}`, 'error')
  }
  await load()
}

async function deleteGroup(group, count) {
  const ok = await confirmAction({ title: `删除分组 ${group.name}？`, message: count ? `分组里的 ${count} 张卡片不会被删除，会移到“未分组”。` : '这个分组是空的。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/navigation/groups/${group.group_id}`, { method: 'DELETE' })
    notify(`已删除分组 ${group.name}`, 'ok')
  } catch (failure) {
    notify(`删除失败：${failure.message}`, 'error')
  }
  await load()
}

async function loadCandidates(reconcile = false) {
  discovery.loading = true
  discovery.error = ''
  try {
    if (reconcile) {
      const result = await apiPost('/api/navigation/discovery-state/reconcile', { apply: true })
      discovery.note = result?.available === false ? 'Docker 不可用，无法扫描容器。' : `扫描完成：新增 ${result?.inserted ?? 0} 个，更新 ${result?.updated ?? 0} 个，${result?.marked_missing ?? 0} 个容器已不存在。`
    }
    const path = discovery.filter === 'all' ? '/api/navigation/discovery-state/candidates' : `/api/navigation/discovery-state/candidates?lifecycle_state=${discovery.filter}`
    discovery.items = (await apiGet(path))?.items || []
  } catch (failure) {
    discovery.error = failure.message
  } finally {
    discovery.loading = false
    discovery.loaded = true
  }
}

async function setCandidate(item, action) {
  try {
    await apiPost(`/api/navigation/discovery-state/candidates/${item.candidate_id}/${action}`)
  } catch (failure) {
    notify(`操作失败：${failure.message}`, 'error')
  }
  loadCandidates()
}

function showTab(key) {
  tab.value = key
  if (key === 'discovery' && !discovery.loaded) loadCandidates(true)
}

onMounted(load)
</script>

<template>
  <div class="module-page">
    <ImportDrawer v-if="importing" @close="importing = false" @imported="load" />
    <section class="page-strip">
      <p class="page-lead">{{ summary }}</p>
      <div class="admin-actions">
        <template v-if="isAdmin && tab === 'cards'">
          <button type="button" class="admin-button primary" @click="openCard()">新建卡片</button>
          <button type="button" class="admin-button" @click="openGroup()">新建分组</button>
          <button type="button" class="admin-button" @click="importing = true">导入</button>
        </template>
        <button v-if="tab === 'discovery'" type="button" class="admin-button primary" :disabled="discovery.loading" @click="loadCandidates(true)">{{ discovery.loading ? '正在扫描' : '扫描容器' }}</button>
        <button v-else type="button" class="admin-button" @click="load">刷新</button>
      </div>
    </section>
    <div v-if="canOperate" class="admin-toolbar">
      <div class="admin-segmented" role="tablist" aria-label="导航">
        <button type="button" role="tab" :aria-selected="tab === 'cards'" @click="showTab('cards')">卡片与分组</button>
        <button type="button" role="tab" :aria-selected="tab === 'discovery'" @click="showTab('discovery')">从容器发现</button>
      </div>
    </div>

    <template v-if="tab === 'cards'">
      <p v-if="error" class="admin-error">{{ error }}</p>
      <p v-if="isAdmin" class="admin-hint">可以按用户限制卡片：例如让孩子只看到影音类服务。管理员始终能看到全部卡片；展示屏只显示对所有人可见的卡片和明确允许其绑定账号的卡片。</p>
      <p v-if="loaded && !sections.length && !error" class="admin-empty">{{ isAdmin ? '还没有导航卡片。可以手动新建，或者在“从容器发现”里打开自动容器卡片。' : '还没有导航卡片。' }}</p>
      <section v-for="(section, groupIndex) in sections" :key="section.group.group_id" class="ledger-group">
        <div class="group-head">
          <h2>{{ section.group.name }} <span class="seg-count">{{ section.cards.length }}</span> <span v-if="!section.group.visibility" class="chip">已隐藏</span></h2>
          <div v-if="isAdmin && section.group.group_id !== '__ungrouped__'" class="row-actions">
            <button type="button" class="admin-button small" :disabled="groupIndex === 0" aria-label="上移分组" @click="moveGroup(groupIndex, -1)">↑</button>
            <button type="button" class="admin-button small" :disabled="groupIndex === sortedGroups.length - 1" aria-label="下移分组" @click="moveGroup(groupIndex, 1)">↓</button>
            <button type="button" class="admin-button small" @click="openCard(null, null, section.group.group_id)">添加卡片</button>
            <button type="button" class="admin-button small" @click="openGroup(section.group)">重命名</button>
            <button type="button" class="admin-button small" @click="toggleGroupHidden(section.group)">{{ section.group.visibility ? '隐藏' : '显示' }}</button>
            <button type="button" class="admin-button small danger" @click="deleteGroup(section.group, section.cards.length)">删除</button>
          </div>
        </div>
        <ul class="remote-list nav-list">
          <li v-for="(card, index) in section.cards" :key="card.card_id" :class="{ dimmed: card.hidden }">
            <span v-if="textIcon(card)" class="nav-icon text-icon" translate="no" :data-len="textIcon(card).text.length" :style="{ '--text-icon': textIcon(card).color }">{{ textIcon(card).text }}</span>
            <img v-else class="nav-icon" :src="iconUrl(card.icon_ref)" alt="" loading="lazy" @error="onIconError" />
            <div class="grow">
              <strong>{{ card.title }}</strong>
              <span v-if="card.hidden" class="chip">已隐藏</span>
              <span v-if="accessLabel(card)" class="chip">{{ accessLabel(card) }}</span>
              <span v-if="card.card_type === 'container'" class="chip">来自容器</span>
              <span v-else-if="card.settings?.container" class="chip">已关联容器</span>
              <span v-if="card.node_id && card.node_id !== 'local'" class="chip">远程节点</span>
              <span v-if="card.settings?.auto?.removed" class="chip warn">容器已不在</span>
              <span v-if="card.internal_url" class="cell-sub mono">内网 {{ card.internal_url }}</span>
              <span v-if="card.external_url" class="cell-sub mono">外网 {{ card.external_url }}</span>
              <span v-if="!card.internal_url && !card.external_url" class="cell-sub">没有设置访问地址</span>
            </div>
            <div v-if="isAdmin" class="row-actions">
              <button type="button" class="admin-button small" :disabled="index === 0" aria-label="上移" @click="moveCard(section, index, -1)">↑</button>
              <button type="button" class="admin-button small" :disabled="index === section.cards.length - 1" aria-label="下移" @click="moveCard(section, index, 1)">↓</button>
              <button type="button" class="admin-button small" @click="openCard(card)">编辑</button>
              <button type="button" class="admin-button small" @click="toggleCardHidden(card)">{{ card.hidden ? '显示' : '隐藏' }}</button>
              <button type="button" class="admin-button small danger" @click="deleteCard(card)">删除</button>
            </div>
          </li>
          <li v-if="!section.cards.length" class="admin-empty">这个分组还没有卡片。</li>
        </ul>
      </section>
    </template>

    <template v-else>
      <AutoCardsPanel v-if="isAdmin" @scanned="load(); loadCandidates()" />
      <div class="admin-toolbar">
        <div class="admin-segmented" role="group" aria-label="候选状态">
          <button v-for="key in ['pending', 'accepted', 'ignored', 'all']" :key="key" type="button" :aria-pressed="discovery.filter === key" @click="discovery.filter = key; loadCandidates()">{{ key === 'all' ? '全部' : LIFECYCLE[key][1] }}</button>
        </div>
      </div>
      <p class="admin-hint">本机容器的发现记录：自动建卡片打开时，有端口的容器会自动变成“已添加”；没有端口的留在这里，可以手动添加。给容器加上标签 qnap.monitoring.url、qnap.monitoring.title、qnap.monitoring.group，可以自动带出地址、名称和分组。</p>
      <p v-if="discovery.note" class="admin-hint">{{ discovery.note }}</p>
      <p v-if="discovery.error" class="admin-error">{{ discovery.error }}</p>
      <ul class="remote-list nav-list">
        <li v-for="item in discovery.items" :key="item.candidate_id" :class="{ dimmed: item.presence_state === 'missing' }">
          <img class="nav-icon" :src="iconUrl(item.icon_ref)" alt="" loading="lazy" @error="onIconError" />
          <div class="grow">
            <strong>{{ item.title || item.name }}</strong>
            <span class="tone-label" :data-tone="(LIFECYCLE[item.lifecycle_state] || ['muted'])[0]">{{ (LIFECYCLE[item.lifecycle_state] || [null, item.lifecycle_state])[1] }}</span>
            <span v-if="item.presence_state === 'missing'" class="chip">容器已不存在</span>
            <span class="cell-sub mono">{{ item.image }}</span>
            <span class="cell-sub">{{ item.suggested_internal_url || item.suggested_external_url || '没有识别到网页地址' }}{{ item.group_name ? `，建议分组：${item.group_name}` : '' }}，最近出现 {{ formatRelative(item.last_seen_at) }}</span>
          </div>
          <div class="row-actions">
            <template v-if="item.lifecycle_state === 'pending'">
              <button v-if="isAdmin && item.presence_state === 'active'" type="button" class="admin-button small primary" @click="openCard(null, item)">添加为卡片</button>
              <button type="button" class="admin-button small" @click="setCandidate(item, 'ignore')">忽略</button>
            </template>
            <button v-else-if="item.lifecycle_state === 'ignored'" type="button" class="admin-button small" @click="setCandidate(item, 'reopen')">恢复</button>
          </div>
        </li>
        <li v-if="discovery.loaded && !discovery.items.length && !discovery.error" class="admin-empty">没有{{ discovery.filter === 'all' ? '' : LIFECYCLE[discovery.filter][1] }}的容器。</li>
      </ul>
    </template>

    <AdminDialog :open="form.open" :title="form.card ? `编辑 ${form.card.title}` : form.candidate ? '添加为导航卡片' : '新建导航卡片'" wide @close="form.open = false">
      <form class="form-grid" @submit.prevent="submitCard">
        <label class="form-field">名称<input v-model="form.title" class="admin-input" required maxlength="120" /></label>
        <label class="form-field">分组
          <select v-model="form.group_id" class="admin-select">
            <option value="">未分组</option>
            <option v-for="group in sortedGroups" :key="group.group_id" :value="group.group_id">{{ group.name }}</option>
          </select>
        </label>
        <label class="form-field">内网地址<input v-model="form.internal_url" class="admin-input" type="url" placeholder="http://192.168.1.10:8096" /></label>
        <label class="form-field">外网地址<input v-model="form.external_url" class="admin-input" type="url" placeholder="https://media.example.com" /></label>
        <p class="admin-hint wide">在家里访问时打开内网地址，在外面访问时打开外网地址；只填一个时都用这一个。</p>
        <label class="form-field wide">实时数据来源
          <select v-model="form.instance_id" class="admin-select">
            <option value="">不显示实时数据</option>
            <option v-for="item in instances" :key="item.instance_id" :value="item.instance_id">{{ item.name }}</option>
          </select>
          <span class="cell-sub">关联集成中心里的服务后，服务桌面上的这张卡片会显示它的状态和关键数据，例如下载速度、正在播放的内容。</span>
        </label>
        <div class="form-field wide">图标<IconPicker v-model="form.icon_ref" :suggestion="form.external_url || form.internal_url" /></div>
        <div class="form-field wide">
          <label class="text-icon-field">文字图标（可选，最多 4 个字；填了就代替上面的图片）
            <input v-model="form.text_icon" class="admin-input" maxlength="4" placeholder="影视" />
          </label>
          <div class="swatches" role="group" aria-label="图标颜色">
            <button v-for="color in TEXT_ICON_COLORS" :key="color" type="button" :aria-pressed="form.text_color === color" :aria-label="`颜色 ${color}`" :style="{ background: color }" @click="form.text_color = color"></button>
            <span v-if="form.text_icon.trim()" class="nav-icon text-icon" translate="no" :data-len="Array.from(form.text_icon.trim()).length" :style="{ '--text-icon': form.text_color }">{{ form.text_icon.trim() }}</span>
          </div>
        </div>
        <div class="form-field wide">
          <span>谁能看到</span>
          <div class="admin-segmented" role="group" aria-label="谁能看到">
            <button type="button" :aria-pressed="!form.restricted" @click="form.restricted = false">所有人</button>
            <button type="button" :aria-pressed="form.restricted" @click="form.restricted = true">指定用户</button>
          </div>
          <div v-if="form.restricted" class="chip-row access-list">
            <button v-for="item in restrictable" :key="item.id" type="button" class="rule-chip" :aria-pressed="form.allowed.includes(item.id)" @click="toggleAllowed(item.id)">{{ item.username }}（{{ ROLE_NAMES[item.role] }}）</button>
            <span v-if="!restrictable.length" class="cell-sub">还没有非管理员账号。管理员总能看到全部卡片。</span>
          </div>
        </div>
        <label class="form-check wide"><input v-model="form.hidden" type="checkbox" /> 在看板上隐藏这张卡片</label>
        <p v-if="form.error" class="admin-error wide">{{ form.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="form.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="form.busy">{{ form.busy ? '正在保存' : '保存' }}</button>
        </div>
      </form>
    </AdminDialog>

    <AdminDialog :open="groupForm.open" :title="groupForm.group ? '重命名分组' : '新建分组'" @close="groupForm.open = false">
      <form class="form-grid" @submit.prevent="submitGroup">
        <label class="form-field wide">分组名称<input v-model="groupForm.name" class="admin-input" required maxlength="64" placeholder="例如：影音、下载、网络" /></label>
        <p v-if="groupForm.error" class="admin-error wide">{{ groupForm.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="groupForm.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="groupForm.busy">保存</button>
        </div>
      </form>
    </AdminDialog>
  </div>
</template>

<style scoped>
.group-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 12px; margin-bottom: 6px; }
.group-head h2 { margin: 0; }
.nav-list li { align-items: flex-start; }
.nav-list li.dimmed { opacity: .55; }
.nav-icon { flex: none; width: 36px; height: 36px; object-fit: contain; border-radius: 8px; }
.text-icon { display: inline-flex; align-items: center; justify-content: center; overflow: hidden; background: var(--text-icon, #2563eb); color: #fff; font-size: 14px; font-weight: 700; line-height: 1; white-space: nowrap; }
.text-icon[data-len="3"], .text-icon[data-len="4"] { font-size: 10px; }
.text-icon-field { display: grid; gap: 6px; }
.swatches { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 8px; }
.swatches button { width: 24px; height: 24px; padding: 0; border: 2px solid transparent; border-radius: 50%; cursor: pointer; }
.swatches button[aria-pressed="true"] { border-color: var(--skin-text, currentColor); }
.nav-list .chip { margin-left: 6px; }
.access-list { margin-top: 8px; }
.rule-chip { min-height: 28px; padding: 0 10px; border: 1px solid var(--skin-border); border-radius: 999px; background: transparent; color: var(--skin-muted); font-size: 13px; }
.rule-chip[aria-pressed="true"] { border-color: var(--skin-accent); background: color-mix(in srgb, var(--skin-accent) 18%, transparent); color: var(--skin-text); }
@media (max-width: 860px) {
  .nav-list li { flex-wrap: wrap; }
  .nav-list .row-actions { width: 100%; justify-content: flex-start; padding-left: 48px; }
}
</style>
