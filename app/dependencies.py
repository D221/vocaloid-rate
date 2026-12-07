import gettext
import logging
from functools import lru_cache
from gettext import NullTranslations

from fastapi import Cookie, Depends, Request
from fastapi.templating import Jinja2Templates

from app.auth import get_optional_current_user
from app.config import get_public_base_url, is_local_mode
from app.constants import (
    BASE_DIR,
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    get_resource_base_path,
)
from app.database import SessionLocal

logger = logging.getLogger(__name__)


templates = Jinja2Templates(directory=BASE_DIR / "templates")


async def get_slim_mode(viewModeSlim: str | None = Cookie(None)) -> bool:
    return viewModeSlim == "true"


def get_locale(request: Request) -> str:
    lang_query = request.query_params.get("lang")
    if lang_query and lang_query in SUPPORTED_LOCALES:
        return lang_query

    lang_cookie = request.cookies.get("language")
    if lang_cookie and lang_cookie in SUPPORTED_LOCALES:
        return lang_cookie

    accept_language = request.headers.get("accept-language")
    if accept_language:
        for lang_code in accept_language.split(","):
            lang_code_clean = lang_code.strip().split(";")[0].lower()

            if lang_code_clean in SUPPORTED_LOCALES:
                return lang_code_clean

            base_lang = lang_code_clean.split("-")[0]
            if base_lang in SUPPORTED_LOCALES:
                return base_lang

    return DEFAULT_LOCALE


class TranslationProxy(NullTranslations):
    """Gettext catalogue wrapper that remembers the locale it was loaded for.

    Subclasses the standard library ``NullTranslations`` so the runtime needs
    only ``gettext``: Babel is a build-time tool (``pybabel`` compile/extract)
    and its ~31 MB of locale data has no business in the function bundle.
    """

    def __init__(self, inner_translation: NullTranslations, language: str) -> None:
        super().__init__()
        self._inner = inner_translation
        self._language = language

    def gettext(self, message: str) -> str:
        return self._inner.gettext(message)

    def ngettext(self, msgid1: str, msgid2: str, n: int) -> str:
        return self._inner.ngettext(msgid1, msgid2, n)

    def info(self) -> dict:
        data = {}
        if hasattr(self._inner, "info"):
            try:
                data.update(self._inner.info())
            except Exception:  # noqa: BLE001 - Babel info() is optional
                data = {}
        data.setdefault("language", self._language)
        return data

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


# Routes and template helpers annotate the catalogue with this name; it is the
# object get_translations() returns, and its interface is plain gettext.
Translations = TranslationProxy


@lru_cache(maxsize=len(SUPPORTED_LOCALES))
def _load_translations(locale: str) -> TranslationProxy:
    """Load and parse a locale catalogue once per process (the catalogue is
    immutable per deploy). Reused across requests instead of re-reading the
    .mo file from disk on every invocation."""
    base_path = get_resource_base_path()
    locales_path = base_path / "locales"

    try:
        logger.debug(
            "Loading translations from: %s for locale %s",
            locales_path,
            locale,
        )
        translations = gettext.translation(
            "messages", localedir=str(locales_path), languages=[locale]
        )
        return TranslationProxy(translations, locale)
    except Exception:  # noqa: BLE001 - a missing catalogue falls back to the default
        logger.warning(
            "Translations not found for %s at %s. Falling back to default.",
            locale,
            locales_path,
        )
        return TranslationProxy(NullTranslations(), locale)


def get_translations(
    locale: str = Depends(get_locale),
) -> Translations:
    return _load_translations(locale)


async def locale_template_response(
    template_name: str,
    context: dict,
    request: Request,
    translations: Translations,
):
    context["locale"] = translations.info()["language"]
    context["is_local_env"] = is_local_mode()
    context.setdefault("canonical_url", f"{get_public_base_url()}{request.url.path}")

    if "current_user" not in context:
        db = SessionLocal()
        try:
            user = await get_optional_current_user(request, None, db)
            context["current_user"] = user
        finally:
            db.close()

    response = templates.TemplateResponse(request, template_name, context)
    # Only emit the language cookie when it actually changes, so repeat anonymous
    # visitors (and crawlers that send no cookie) don't get a Set-Cookie on every
    # response — which would otherwise defeat edge caching.
    if request.cookies.get("language") != get_locale(request):
        response.set_cookie(key="language", value=get_locale(request))
    return response


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
