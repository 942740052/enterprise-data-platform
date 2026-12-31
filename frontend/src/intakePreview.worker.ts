// Parse only in the operator's browser. One selected sheet goes to the ordinary CSV endpoint.
import readXlsxFile, { readSheetNames } from 'read-excel-file/web-worker'
import Papa from 'papaparse'

function field(value: unknown) {
  if (value instanceof Date) return value.toISOString().replace(/T00:00:00\.000Z$/, '')
  return value == null ? '' : String(value)
}

self.onmessage = async ({ data }: MessageEvent<{ file: File, sheet?: string }>) => {
  try {
    const { file } = data
    let csv = file
    let sheets: string[] = []
    let sheet = ''
    if (/\.xlsx$/i.test(file.name)) {
      sheets = await readSheetNames(file)
      sheet = data.sheet ?? sheets[0]
      const rows = await readXlsxFile(file, { sheet, trim: false })
      if (!rows.length || rows.length > 100001 || rows[0].length > 64) throw Error()
      csv = new File([Papa.unparse(rows.map(row => row.map(field)))],
        file.name.replace(/\.xlsx$/i, '.csv'), { type: 'text/csv' })
    }
    if (csv.size > 8388608) throw Error()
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
    self.postMessage({ error: '文件读取失败。请检查文件编码与格式，或将所需工作表另存为 UTF-8 CSV 后导入。' })
  }
}
