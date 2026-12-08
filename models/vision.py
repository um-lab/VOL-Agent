"""Text embedding support through OpenRouter."""
def call_embedding(texts, *, model='openai/text-embedding-3-small', base_url='https://openrouter.ai/api/v1', api_key=None):
    import os
    import requests
    if base_url.rstrip('/') != 'https://openrouter.ai/api/v1':
        raise ValueError('Embedding endpoint must be OpenRouter')
    key = api_key or os.environ.get('OPENROUTER_API_KEY')
    if not key:
        raise RuntimeError('Missing OPENROUTER_API_KEY')
    single = isinstance(texts, str)
    inputs = [texts] if single else list(texts)
    if not inputs:
        return []
    response = requests.post(base_url.rstrip('/') + '/embeddings', headers={'Authorization': 'Bearer ' + key},
                             json={'model': model, 'input': inputs}, timeout=(20, 600), allow_redirects=False)
    response.raise_for_status()
    data = response.json().get('data') or []
    if len(data) != len(inputs):
        raise ValueError('OpenRouter embedding response count mismatch')
    data.sort(key=lambda item: item['index'])
    vecs = [list(item['embedding']) for item in data]
    return vecs[0] if single else vecs

def cosine_similarity(a: 'list[float]', b: 'list[float]') -> float:
    import math
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum((x * y for x, y in zip(a, b)))
    na = math.sqrt(sum((x * x for x in a)))
    nb = math.sqrt(sum((y * y for y in b)))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
