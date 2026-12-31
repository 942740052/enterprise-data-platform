export type Status = 'SUCCEEDED' | 'FAILED' | 'RUNNING' | 'INTERRUPTED'
export interface SnapshotSource {
  jobId: number
  planId: number | null
  connectionName: string
  sourceTable: string
  rowCount: number
  finishedAt: string
}

export function snapshotLabel(source: SnapshotSource) {
  const file = source.sourceTable === 'upload' && / · [a-f0-9]{8}$/.test(source.connectionName)
  return file ? source.connectionName.replace(/ · [a-f0-9]{8}$/, '') : source.connectionName + ' / ' + source.sourceTable
}
export interface Batch {
  workspaceId: string
  datasetId: string
  batchId: number
  status: Status
  startedAt: string
  finishedAt: string | null
}
export function batchSeconds(batch: Batch, asOf: string) {
  const seconds = (Date.parse(batch.finishedAt ?? asOf) - Date.parse(batch.startedAt)) / 1000
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : null
}
export interface State extends Omit<Batch, 'finishedAt'> {
  connector: string | null
  metricCount: number
  releaseId: number | null
  publishedBatchId: number | null
  dataAsOf: string | null
  staleReason: string | null
  phase: string
  checks: number
  passed: number
  diagnosticCode: string | null
}
export interface Source {
  dataset: { workspaceId: string, datasetId: string, name: string }
  state: State | null
}
export interface Overview { asOf: string, sources: Source[], batches: Batch[] }
export interface Run {
  batchId: number
  datasetId: string
  scheduledFor: string | null
  backfillId: string | null
  attempt: number
  status: Status
  phase: 'extract' | 'build' | 'publish'
  startedAt: string
  finishedAt: string | null
  releaseId: number | null
  diagnosticCode: string | null
  syncMode: 'snapshot' | 'incremental' | 'partition_snapshot' | null
  inputRows: number | null
  lowerRevision: string | null
  upperRevision: string | null
  hasQualityResults: boolean
}

export interface Page {
  runs: Run[]
  nextBefore: number | null
}
