"""Nexus — self-evolving agentic platform.

LEGADO CONGELADO: o platform roda `platform_core` (core/src/platform_core).
Não edite esta árvore para mudar comportamento — não tem efeito em runtime.
"""

from importlib import metadata

try:
    __version__ = metadata.version("nexus")
except metadata.PackageNotFoundError:
    __version__ = "dev"
