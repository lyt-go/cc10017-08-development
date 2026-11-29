import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

export type HandoverSegment = {
  测线编号: string
  '起始里程(m)': number
  '终止里程(m)': number
  '有效半径(m)'?: number | null
  备注说明?: string | null
}

export type BatchHandoverResult = {
  ok: boolean
  message: string
  移交批次: string
  写入: EntryRow[]
  重复: { 测线编号: string; 原因: string; 既有记录id?: number }[]
  拒收: { 测线编号: string; 原因: string }[]
}

export type ReviewResult = {
  ok: boolean
  message: string
  剖面id: number
  剖面编号: string
  所属项目: string
  可受理里程: { '起始里程(m)': number; '终止里程(m)': number }[]
  '可受理里程总长(m)': number
  受理明细: Record<string, unknown>[]
  覆盖冲突: Record<string, unknown>[]
  待核清单: Record<string, unknown>[]
  无效移交单: Record<string, unknown>[]
}

/** 物探处理 → 剖面编绘：批量登记带起止里程的区段移交单。 */
export async function batchHandover(
  projectNo: string,
  segments: HandoverSegment[],
  extra: { 移交批次?: string; 移交人?: string; 移交时间?: string; 备注说明?: string } = {},
): Promise<BatchHandoverResult> {
  const response = await request('/api/section_handover/batch', {
    method: 'POST',
    body: JSON.stringify({ 所属项目: projectNo, 区段列表: segments, ...extra }),
  })
  return await response.json()
}

/** 后到测线更正区段有效半径，并同步回写测线。 */
export async function correctHandoverRadius(
  id: number,
  radius: number,
): Promise<ActionResult> {
  const response = await request(`/api/section_handover/${id}/correct-radius`, {
    method: 'POST',
    body: JSON.stringify({ '有效半径(m)': radius }),
  })
  return await response.json()
}

/** 剖面提交审核：关联区段移交单，返回可受理里程、覆盖冲突与待核清单。 */
export async function submitProfileReview(
  profileId: number,
  handoverIds: number[],
  remark = '',
): Promise<ReviewResult> {
  const response = await request(`/api/profile_section/${profileId}/submit-review`, {
    method: 'POST',
    body: JSON.stringify({ handover_ids: handoverIds, remark }),
  })
  return await response.json()
}
