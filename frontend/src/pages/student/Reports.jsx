import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function Reports() {
  const { showToast } = useToast()
  const [reports, setReports] = useState([])
  const [semesters, setSemesters] = useState([])
  const [scope, setScope] = useState('semester')
  const [semesterId, setSemesterId] = useState('')
  const [format, setFormat] = useState('pdf')
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [upgradeRequired, setUpgradeRequired] = useState(false)

  const load = () => {
    Promise.all([client.get('/reports'), client.get('/semesters')]).then(([r, s]) => {
      setReports(r.data.reports)
      setSemesters(s.data.semesters)
      if (s.data.semesters.length) setSemesterId(s.data.semesters[0].id)
    }).catch(() => {}).finally(() => setLoading(false))
  }
  useEffect(()=>{load()},[])

  const handleGenerate = async () => {
    setGenerating(true)
    try {
      const res = await client.post('/reports', { scope, semester_id: semesterId, format })
      showToast(res.data.message, 'success')
      load()
    } catch (err) {
      if (err?.response?.data?.upgrade_required) setUpgradeRequired(true)
      else showToast(extractErrorMessage(err), 'error')
    } finally {
      setGenerating(false)
    }
  }

  const handleDownload = async (id, fmt) => {
    try {
      const res = await client.get(`/reports/${id}/download`, { responseType: 'blob' })
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      a.download = `report_${id}.${fmt}`
      a.click()
    } catch (err) {
      showToast('Could not download report.', 'error')
    }
  }

  return (
    <>
      <PageHeader title="Performance Reports" />
      <div className="page-body">
        {upgradeRequired && <div className="upgrade-banner mb-24"><div><strong>Unlock performance reports</strong><span>PDF and CSV reports are available with premium access.</span></div><a className="btn btn-primary btn-sm" href="/payments">View subscription</a></div>}
        <div className="card mb-24">
          <h3 className="card-title">Generate a New Report</h3>
          <div className="grid grid-3 mb-16">
            <div className="field">
              <label htmlFor="reports-1">Semester</label>
              <select id="reports-1" value={semesterId} onChange={(e) => setSemesterId(e.target.value)}>
                {semesters.map((s) => <option key={s.id} value={s.id}>{s.semester_name}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="reports-b1">Format</label>
              <select id="reports-b1" value={format} onChange={(e) => setFormat(e.target.value)}>
                <option value="pdf">PDF</option>
                <option value="csv">CSV</option>
              </select>
            </div>
            <div className="field" style={{ display: 'flex', alignItems: 'flex-end' }}>
              <button className="btn btn-gold btn-block" onClick={handleGenerate} disabled={generating || !semesterId}>
                {generating ? 'Generating...' : 'Generate Report'}
              </button>
            </div>
          </div>
        </div>

        <div className="card">
          <h3 className="card-title">Report History</h3>
          {loading ? <Spinner /> : reports.length === 0 ? <EmptyState message="No reports generated yet." /> : (
            <table>
              <thead><tr><th>Type</th><th>Generated</th><th></th></tr></thead>
              <tbody>
                {reports.map((r) => (
                  <tr key={r.id}>
                    <td style={{ textTransform: 'uppercase' }}>{r.report_type}</td>
                    <td>{parseServerTime(r.generated_at).toLocaleString()}</td>
                    <td><button className="btn btn-outline btn-sm" onClick={() => handleDownload(r.id, r.report_type)}>Download</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  )
}
