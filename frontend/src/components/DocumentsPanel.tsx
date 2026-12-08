import { useCallback, useEffect, useState, type ChangeEvent } from 'react'
import { useAuth } from '../context/useAuth'
import { apiRequest } from '../lib/api'
import './DocumentsPanel.css'

interface DocumentItem {
  id: string
  filename: string
  file_size: number
  mime_type: string
  page_count: number | null
  status: string
  created_at: string
  updated_at: string
}

interface DocumentListResponse {
  items: DocumentItem[]
  total: number
  skip: number
  limit: number
}

interface UploadResponse {
  message: string
  document: DocumentItem
}

interface PreviewResponse {
  document_id: string
  filename: string
  page_count: number | null
  preview_url: string
  expires_in: number
}

interface DeleteResponse {
  message: string
  document_id: string
}

const PAGE_SIZE = 20

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function formatDate(value: string): string {
  return new Date(value).toLocaleString()
}

export default function DocumentsPanel() {
  const { session } = useAuth()
  const accessToken = session?.access_token

  const [documents, setDocuments] = useState<DocumentItem[]>([])
  const [total, setTotal] = useState(0)
  const [skip, setSkip] = useState(0)
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [activePreview, setActivePreview] = useState<PreviewResponse | null>(null)
  const [previewLoadingId, setPreviewLoadingId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const loadDocuments = useCallback(async (pageOffset = skip) => {
    if (!accessToken) return

    setLoading(true)
    setError('')

    try {
      const result = await apiRequest<DocumentListResponse>(
        `/api/v1/documents/?skip=${pageOffset}&limit=${PAGE_SIZE}`,
        { accessToken },
      )
      setDocuments(result.items)
      setTotal(result.total)
      setSkip(result.skip)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load documents.')
    } finally {
      setLoading(false)
    }
  }, [accessToken, skip])

  useEffect(() => {
    void loadDocuments(0)
  }, [loadDocuments])

  async function handleUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file || !accessToken) return

    if (file.type !== 'application/pdf' && !file.name.toLowerCase().endsWith('.pdf')) {
      setError('Please select a PDF file.')
      return
    }

    if (file.size > 50 * 1024 * 1024) {
      setError('The PDF must be 50 MB or smaller.')
      return
    }

    const formData = new FormData()
    formData.append('file', file)

    setUploading(true)
    setError('')
    setNotice('')

    try {
      await apiRequest<UploadResponse>('/api/v1/documents/upload', {
        method: 'POST',
        accessToken,
        body: formData,
      })
      setNotice('PDF uploaded successfully.')
      setActivePreview(null)
      await loadDocuments(0)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'PDF upload failed.')
    } finally {
      setUploading(false)
    }
  }

  async function handlePreview(document: DocumentItem) {
    if (!accessToken) return

    setPreviewLoadingId(document.id)
    setError('')
    setNotice('')

    try {
      const result = await apiRequest<PreviewResponse>(
        `/api/v1/documents/${encodeURIComponent(document.id)}/preview`,
        { accessToken },
      )
      setActivePreview(result)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to open PDF preview.')
    } finally {
      setPreviewLoadingId(null)
    }
  }

  async function handleDelete(document: DocumentItem) {
    if (!accessToken) return
    const confirmed = window.confirm(
      `Permanently delete "${document.filename}" from Teaching Studio?`,
    )
    if (!confirmed) return

    setDeletingId(document.id)
    setError('')
    setNotice('')

    try {
      await apiRequest<DeleteResponse>(
        `/api/v1/documents/${encodeURIComponent(document.id)}`,
        { method: 'DELETE', accessToken },
      )
      if (activePreview?.document_id === document.id) {
        setActivePreview(null)
      }
      setNotice('Document deleted successfully.')
      const nextSkip = documents.length === 1 && skip > 0 ? Math.max(0, skip - PAGE_SIZE) : skip
      await loadDocuments(nextSkip)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Document deletion failed.')
    } finally {
      setDeletingId(null)
    }
  }

  const hasPreviousPage = skip > 0
  const hasNextPage = skip + documents.length < total

  return (
    <section className="documents-panel" aria-labelledby="documents-heading">
      <div className="documents-heading-row">
        <div>
          <p className="documents-eyebrow">SOURCE MATERIAL</p>
          <h2 id="documents-heading">Document library</h2>
          <p className="documents-description">
            Upload, preview and manage your teaching PDFs.
          </p>
        </div>

        <label className={`document-upload-button${uploading ? ' is-disabled' : ''}`}>
          <span>{uploading ? 'Uploading...' : '＋ Upload PDF'}</span>
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={handleUpload}
            disabled={uploading}
            aria-label="Upload PDF"
          />
        </label>
      </div>

      {error && <p className="documents-alert documents-alert-error" role="alert">{error}</p>}
      {notice && <p className="documents-alert documents-alert-success" role="status">{notice}</p>}

      {loading ? (
        <div className="documents-empty-state">Loading your documents...</div>
      ) : documents.length === 0 ? (
        <div className="documents-empty-state">
          <span className="documents-empty-icon">▤</span>
          <strong>No documents yet</strong>
          <span>Upload a PDF to start building your question library.</span>
        </div>
      ) : (
        <div className="documents-list">
          {documents.map((document) => (
            <article className="document-row" key={document.id}>
              <div className="document-file-icon" aria-hidden="true">PDF</div>
              <div className="document-main">
                <strong title={document.filename}>{document.filename}</strong>
                <span>
                  {document.page_count ?? '—'} pages · {formatFileSize(document.file_size)} · {formatDate(document.created_at)}
                </span>
              </div>
              <span className="document-status">{document.status}</span>
              <div className="document-actions">
                <button
                  type="button"
                  className="document-action-primary"
                  onClick={() => void handlePreview(document)}
                  disabled={previewLoadingId === document.id || deletingId === document.id}
                >
                  {previewLoadingId === document.id ? 'Opening...' : 'Preview'}
                </button>
                <button
                  type="button"
                  className="document-action-danger"
                  onClick={() => void handleDelete(document)}
                  disabled={deletingId === document.id || previewLoadingId === document.id}
                >
                  {deletingId === document.id ? 'Deleting...' : 'Delete'}
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      <div className="documents-pagination">
        <span>{total === 0 ? '0 documents' : `Showing ${skip + 1}–${skip + documents.length} of ${total}`}</span>
        <div>
          <button
            type="button"
            onClick={() => void loadDocuments(Math.max(0, skip - PAGE_SIZE))}
            disabled={!hasPreviousPage || loading}
          >
            Previous
          </button>
          <button
            type="button"
            onClick={() => void loadDocuments(skip + PAGE_SIZE)}
            disabled={!hasNextPage || loading}
          >
            Next
          </button>
        </div>
      </div>

      {activePreview && (
        <section className="document-preview" aria-label="PDF preview">
          <div className="document-preview-header">
            <div>
              <strong>{activePreview.filename}</strong>
              <span>
                {activePreview.page_count ?? '—'} pages · Temporary preview link expires in 5 minutes
              </span>
            </div>
            <div className="document-preview-actions">
              <button
                type="button"
                onClick={() => {
                  const link = document.createElement('a')
                  link.href = activePreview.preview_url
                  link.target = '_blank'
                  link.rel = 'noopener noreferrer'
                  link.click()
                }}
              >
                Open in new tab
              </button>
              <button type="button" onClick={() => setActivePreview(null)}>Close</button>
            </div>
          </div>
          <iframe
            className="document-preview-frame"
            src={activePreview.preview_url}
            title={`Preview of ${activePreview.filename}`}
          />
        </section>
      )}
    </section>
  )
}
