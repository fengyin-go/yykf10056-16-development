/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

/** 输入型动作：在弹窗里补齐样本转检交接单字段后再执行。 */
export type ActionInput = {
  fields: string[]
  labels?: Record<string, string>
  defaults?: Record<string, string>
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  /** 跨模块带参查询：在表格里按行号回看样本归属。 */
  rowQueries?: { label: string; endpoint: string; param: string }[]
  /** 跨模块无参入口。 */
  extraLinks?: { label: string; endpoint: string }[]
  /** 需要补录字段的动作。 */
  actionInputs?: Record<string, ActionInput>
  /** 看板第 2、3 张卡对应的状态；缺省为待确认和已确认。 */
  metricStatuses?: [string, string]
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
