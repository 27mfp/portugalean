"""The number and link formats DRE prints for EU acts."""

import re

NUMBER = r"(?:(?:CE|UE|CEE)/)?\d{1,4}/\d{1,4}(?:/(?:CEE|CE|UE|JAI|Euratom))?"

# In DL 152/2009, art. 4.º, and CIRC 95.º, replacement characters stand
# where the opening tag ends. DL 36-A/2011, art. 1.º, also has an intact
# opening tag with a broken closing tag. Only keep a delimited number.
_TITLE = (
    r'<a\s+href="eurlex\.asp\?ano=\d{4}&id=3\d{2}[LRD]\d{4}"\s+'
    r'title="Link para (?:Directiva|Diretiva|Decisão|Regulamento) da Comunidade Europeia'
)
_DAMAGED_END = r"!\ufffd+"
DAMAGED_OPEN = _TITLE + _DAMAGED_END
CLOSE = r"(?:</a>|</`\ufffd+)"
LINK = re.compile(rf'{_TITLE}(?:{_DAMAGED_END}|">)(?P<label>{NUMBER}){CLOSE}', re.IGNORECASE)
