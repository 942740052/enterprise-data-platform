// Parse only in the operator's browser. One selected sheet goes to the ordinary CSV endpoint.
import readXlsxFile, { readSheetNames } from 'read-excel-file/web-worker'
import Papa from 'papaparse'

function field(value: unknown) {
  if (value instanceof Date) return value.toISOString().replace(/T00:00:00\.000Z$/, '')
  return value == null ? '' : String(value)
}

self.onmessage = async ({ data }: MessageEvent<{ file: File, sheet?: string }>) => {
  let sheets: string[] = []
  let sheet = ''
  const fail = (error: string) => self.postMessage({ error, sheets, sheet })
  try {
    const { file } = data
    let csv = file
    if (/\.xlsx$/i.test(file.name)) {
      sheets = await readSheetNames(file)
      sheet = data.sheet ?? sheets[0]
      const rows = await readXlsxFile(file, { sheet, trim: false })
      if (rows.length < 2) return fail('当前工作表没有可导入的数据。请选择其他工作表，或补充列名和数据行。')
      if (rows.length > 100001 || rows[0].length > 64) return fail('当前工作表超出 64 列或 10 万行，请切换工作表或拆分后再试。')
      csv = new File([Papa.unparse(rows.map(row => row.map(field)))],
        file.name.replace(/\.xlsx$/i, '.csv'), { type: 'text/csv' })
    }
    if (csv.size > 8388608) return fail('转换后的文件超过 8 MB，请选择其他工作表或拆分后再试。')
    const text = new TextDecoder('utf-8', { fatal: true }).decode(await csv.arrayBuffer())
    const parsed = Papa.parse<string[]>(text, { delimiter: ',', preview: 5, skipEmptyLines: true })
    const headers = parsed.data[0]?.map(h => h.trim())
    if (parsed.errors.length || !headers?.length || headers.length > 64 ||
        headers.some(h => !h || h.length > 80 || /[",\r\n]/.test(h)) ||
        new Set(headers).size !== headers.length || parsed.data.length < 2 ||
        parsed.data.some(row => row.length !== headers.length)) {
      self.postMessage({ error: '请核对首行列名和各行列数。列名须唯一，不能留空或包含双引号、逗号。', sheets, sheet })
      return
    }
    self.postMessage({ csv, sheets, sheet, sample: parsed.data })
  } catch {
    fail(sheets.length ? '当前工作表读取失败，请切换工作表或另存为 UTF-8 CSV 后重试。'
      : '文件读取失败。请检查文件编码与格式，或将所需工作表另存为 UTF-8 CSV 后导入。')
  }
}
