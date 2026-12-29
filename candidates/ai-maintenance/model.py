"""Deterministic offline extractive model. Only provisioned fragments are inputs."""
import json
import re

VERSION='local-extractive-sim-1'
def generate(parts,prompt):
    if prompt['mode']!='extractive' or prompt['version']!='docstring-maintenance-1':
        raise ValueError('提示配置不受支持')
    out=[]
    for part in parts:
        text=' '.join(part['raw'].split())
        sentence=re.split(r'(?<=\.)\s+',text,maxsplit=1)[0]
        out.append(dict(span=part['span'],excerpt=sentence))
    return json.dumps(out)
