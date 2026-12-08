# Optional visual math OCR

Teaching Studio keeps native PDF extraction as the source record. Visual OCR is a separate preview and never overwrites native text.

## Install

Run from the backend directory with the backend virtual environment activated:

```powershell
python -m pip install -r requirements-ocr.txt
```

Pix2Text downloads its model weights on first initialization. The initial download can be large and requires internet access. The first OCR request may therefore take longer than later requests. The current backend adapter selects CPU execution to avoid requiring a CUDA setup.

## Run tests

The service tests use a fake recognizer, so they do not download model weights:

```powershell
python -m unittest discover -s tests -v
```

## API

After signing in, call:

```http
POST /api/v1/documents/{document_id}/math-ocr/{page_number}
Authorization: Bearer <supabase-access-token>
```

The page number is 1-based. The response contains ordered text/formula blocks, their LaTeX or text transcription, confidence score, and page-relative bounding polygon.

Every block is marked `needs_teacher_review: true`. The endpoint does not persist OCR output and does not change the existing extracted page text. This is intentional until the model is benchmarked against the teaching PDFs.
