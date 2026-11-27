"""Safe, structured failure descriptions for live and previously saved analysis runs."""

import re

from openai import APIConnectionError, APIError, APITimeoutError


def failure_details(error):
    cause = error
    chain = [error]
    for _ in range(5):
        if getattr(cause,'__cause__',None) is None:
            break
        cause = cause.__cause__
        chain.append(cause)
    text = ' '.join(str(item) for item in chain).lower()
    status = next((getattr(item,'status_code',None) for item in chain if getattr(item,'status_code',None) is not None),None)
    if status is None and isinstance(error,str):
        match = re.search(r'(?:error code|http|status code|authentication failed)[:\s(]+(\d{3})',text)
        status = int(match[1]) if match else None
    code, message, retryable = 'processing_error', 'Analysis could not finish. Your saved outputs remain available.', False
    if status == 401:
        code,message = 'api_auth','The API rejected the key (401). Check OPENAI_API_KEY for the configured provider.'
    elif status == 403:
        code,message = 'api_permission','The API denied access (403). Check this account’s model permissions.'
    elif status == 404:
        code,message = 'api_model','The API endpoint or model was not found (404). Check OPENAI_BASE_URL and OPENAI_MODEL.'
    elif status == 429:
        code,message,retryable = 'api_quota','The API rate limit or quota was reached (429). Wait and retry; check the provider’s quota if this continues.',True
    elif status is not None and status >= 500:
        connection = 'upstream connection' if any(word in text for word in ['tls','socket','fetch failed']) else 'service'
        code,message,retryable = 'api_service',f'The API provider’s {connection} failed (HTTP {status}). Retry analysis.',True
    elif any(isinstance(item,APITimeoutError) for item in chain) or status == 408 or 'request timed out' in text:
        code,message,retryable = 'api_timeout','The API request timed out. Retry analysis.',True
    elif any(isinstance(item,APIConnectionError) for item in chain):
        code,message,retryable = 'api_connection','Could not reach the API provider. Check the connection and retry.',True
    elif status in {400,422}:
        code,message = 'api_request',f'The API rejected the request (HTTP {status}). Check model support for structured output.'
    elif 'openai_api_key' in text or 'openai_model' in text:
        code,message = 'api_configuration','Set OPENAI_API_KEY and OPENAI_MODEL for the configured provider before analyzing.'
    elif '64,000' in text or '64000' in text:
        code,message = 'summary_limit','The extracted information exceeds the current summary limit. Use a smaller RFQ package.'
    elif any(word in text for word in ['no readable text','no extractable text','tesseract','ocr','upload a pdf']):
        code,message = 'document_reading','The source could not be read. Check the PDF and OCR setup.'
    elif any(word in text for word in ['invalid extraction output','invalid summary output','incomplete or refused','no claims']):
        code,message,retryable = 'model_output','The model returned incomplete or invalid structured output. Retry analysis.',True
    elif isinstance(cause,OSError):
        code,message = 'file_access','A source or output file could not be accessed. Check file availability and permissions.'
    origin = next((item for item in chain if isinstance(item,APIError)),cause)
    return {'code':code,'message':message,'retryable':retryable,'http_status':status,'error_type':type(origin).__name__}


def extraction_failure(extraction):
    chunks = extraction.get('chunks',[])
    for index,chunk in enumerate(chunks,start=1):
        if chunk.get('status') == 'failed':
            failure = dict(chunk.get('failure') or failure_details(chunk.get('error','')))
            failure.update(section=index,total_sections=len(chunks),completed_sections=sum(c.get('status')=='completed' for c in chunks))
            failure['message'] += f' Section {index} of {len(chunks)}; {failure["completed_sections"]} completed.'
            return failure
    return None
