"""Model implementations and versioned artifacts."""

from app.ml.models.artifact import (
    ArtifactError,
    ArtifactNotFoundError,
    ModelArtifact,
    ModelRegistry,
    new_version,
)
from app.ml.models.classifier import ClassifierError, LinearClassifier
from app.ml.models.macbert import (
    MacBertConfig,
    MacBertDependencyError,
    MacBertError,
    MacBertModelPathError,
    MacBertSpoilerModel,
)
from app.ml.models.tfidf import ModelError, TfidfSpoilerModel
from app.ml.models.vectorizer import (
    EmptyVocabularyError,
    OptionalDependencyError,
    TfidfConfig,
    TfidfVectorizer,
    VectorizerError,
)

__all__ = [
    "ArtifactError",
    "ArtifactNotFoundError",
    "ClassifierError",
    "EmptyVocabularyError",
    "LinearClassifier",
    "MacBertConfig",
    "MacBertDependencyError",
    "MacBertError",
    "MacBertModelPathError",
    "MacBertSpoilerModel",
    "ModelArtifact",
    "ModelError",
    "ModelRegistry",
    "OptionalDependencyError",
    "TfidfConfig",
    "TfidfSpoilerModel",
    "TfidfVectorizer",
    "VectorizerError",
    "new_version",
]
