"""
Библиотека ответных действий (подсистема реагирования).

Каждый тип действия — это отдельный промпт-шаблон server/prompts/response_<код>.txt (правится без
пересборки, видно и редактируется через /api/v1/llm/prompts) плюс общие правила
response_common_rules.txt, которые добавляются в начало каждого. Сценарии:
  prevention  — предотвращение (упреждающие меры, пока угроза не набрала охват);
  containment — купирование (реакция на уже распространяющийся материал).

Действия-обращения (deliverable=True) можно отправить письмом: appeal_admin — администрации
площадки первоисточника (moderation_email), appeal_regulator — органу местной власти
(local_authority_email) с копией центрам принятия решений категорий первоисточника.
Новый тип: добавить значение в ResponseAction, запись в _ACTIONS и файл промпта; миграция не нужна
(код хранится в журнале строкой).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.application.services.complaints.documents import RecipientRole

COMMON_RULES_PROMPT = "response_common_rules"


class ResponseAction(StrEnum):
    PREEMPTIVE_EXPLANATION = "preemptive_explanation"  # упреждающее разъяснение
    FACT_REFUTATION = "fact_refutation"                # опровержение фактов
    SOURCE_UNRELIABILITY = "source_unreliability"      # обоснование недостоверности источника
    CHANGE_ANGLE = "change_angle"                      # смена ракурса
    APPEAL_ADMIN = "appeal_admin"                      # обращение к администрации ресурса
    APPEAL_REGULATOR = "appeal_regulator"              # обращение к регулирующему органу
    COUNTER_NARRATIVE = "counter_narrative"            # контрнарратив
    EXPERT_COMMENT = "expert_comment"                  # экспертный комментарий
    OFFICIAL_STATEMENT = "official_statement"          # официальное заявление / пресс-релиз
    FAQ = "faq"                                        # вопросы-ответы


class Scenario(StrEnum):
    PREVENTION = "prevention"
    CONTAINMENT = "containment"


@dataclass(frozen=True)
class ActionSpec:
    code: ResponseAction
    title: str
    description: str
    scenario: Scenario
    # Для обращений: роль основного адресата; None — материал для публикации (не отправляется)
    recipient_role: RecipientRole | None = None
    default_channel: str | None = None

    @property
    def prompt_name(self) -> str:
        return f"response_{self.code.value}"

    @property
    def deliverable(self) -> bool:
        return self.recipient_role is not None


_ACTIONS: tuple[ActionSpec, ...] = (
    ActionSpec(
        ResponseAction.PREEMPTIVE_EXPLANATION, "Упреждающее разъяснение",
        "Материал, объясняющий суть вопроса до того, как недостоверная трактовка наберёт охват",
        Scenario.PREVENTION,
    ),
    ActionSpec(
        ResponseAction.FAQ, "Вопросы-ответы (FAQ)",
        "Разъяснение в формате «вопрос — ответ» для аудитории",
        Scenario.PREVENTION,
    ),
    ActionSpec(
        ResponseAction.APPEAL_ADMIN, "Обращение к администрации ресурса",
        "Письмо администрации (модерации) площадки с просьбой оценить и ограничить материал",
        Scenario.PREVENTION, RecipientRole.MODERATION, "formal_letter",
    ),
    ActionSpec(
        ResponseAction.FACT_REFUTATION, "Опровержение фактов",
        "Последовательное опровержение конкретных утверждений на основе проверяемых данных",
        Scenario.CONTAINMENT,
    ),
    ActionSpec(
        ResponseAction.SOURCE_UNRELIABILITY, "Обоснование недостоверности источника",
        "Аргументированная оценка надёжности источника по признакам из самих материалов, без личных нападок",
        Scenario.CONTAINMENT,
    ),
    ActionSpec(
        ResponseAction.CHANGE_ANGLE, "Смена ракурса",
        "Переосмысление темы: перенос акцента на значимые факты, которые игнорируются исходным материалом",
        Scenario.CONTAINMENT,
    ),
    ActionSpec(
        ResponseAction.COUNTER_NARRATIVE, "Контрнарратив",
        "Альтернативная, подтверждаемая фактами версия событий для аудитории",
        Scenario.CONTAINMENT,
    ),
    ActionSpec(
        ResponseAction.EXPERT_COMMENT, "Экспертный комментарий",
        "Материал от лица профильного эксперта с разъяснением и оценкой",
        Scenario.CONTAINMENT,
    ),
    ActionSpec(
        ResponseAction.OFFICIAL_STATEMENT, "Официальное заявление / пресс-релиз",
        "Официальная позиция организации или органа по событию",
        Scenario.CONTAINMENT,
    ),
    ActionSpec(
        ResponseAction.APPEAL_REGULATOR, "Обращение к регулирующему органу",
        "Письмо в уполномоченный орган с описанием угрозы и просьбой принять меры",
        Scenario.CONTAINMENT, RecipientRole.LOCAL_AUTHORITY, "formal_letter",
    ),
)

_BY_CODE = {a.code: a for a in _ACTIONS}

_SCENARIO_TITLES = {
    Scenario.PREVENTION: "Предотвращение угрозы",
    Scenario.CONTAINMENT: "Купирование угрозы",
}


def get_action(code: ResponseAction | str) -> ActionSpec:
    return _BY_CODE[ResponseAction(code)]


def list_actions() -> list[ActionSpec]:
    return list(_ACTIONS)


def scenario_title(scenario: Scenario) -> str:
    return _SCENARIO_TITLES[scenario]


# ── Справочники параметров (сегмент аудитории, канал, направленность) ────────

@dataclass(frozen=True)
class Option:
    code: str
    title: str
    hint: str  # подсказка для LLM


AUDIENCES: tuple[Option, ...] = (
    Option("general", "Широкая аудитория", "широкая публика без специальной подготовки; простой язык, без жаргона"),
    Option("youth", "Молодёжь", "молодая аудитория; живой, короткий, без канцелярита, без поучений"),
    Option("seniors", "Старшее поколение", "люди старшего возраста; спокойный, уважительный тон, чёткая структура, минимум терминов"),
    Option("parents", "Родители", "родители несовершеннолетних; акцент на безопасности и практических действиях"),
    Option("local_community", "Жители региона", "жители конкретной территории; опора на местный контекст"),
    Option("experts", "Экспертное сообщество", "профильные специалисты; точная терминология, аргументация, ссылки на проверяемые данные"),
    Option("officials", "Должностные лица", "руководители и сотрудники органов власти; деловой стиль, факты, сроки, предлагаемые меры"),
)

CHANNELS: tuple[Option, ...] = (
    Option("social_media", "Пост в соцсети", "короткий пост до ~1000 знаков, цепляющее первое предложение, абзацы по 1–2 предложения"),
    Option("messenger", "Мессенджер / Telegram-канал", "сообщение для канала: компактно, с выделенной сутью в начале"),
    Option("comments", "Ответ в комментариях", "очень коротко (2–5 предложений), вежливо, без полемики"),
    Option("mass_media", "СМИ", "новостной стиль, лид с ответом на вопросы «что, где, когда», цитируемость"),
    Option("official_site", "Сайт организации", "развёрнутый официальный материал с заголовком и подзаголовками"),
    Option("formal_letter", "Официальное письмо", "деловое письмо: обращение, суть, просьба, перечень приложений"),
)

TONES: tuple[Option, ...] = (
    Option("neutral", "Нейтральная", "спокойно и без эмоциональных оценок"),
    Option("official", "Официальная", "официально-деловой стиль"),
    Option("explanatory", "Разъясняющая", "последовательно объясняет, шаг за шагом"),
    Option("empathetic", "Сочувственная", "признаёт тревогу аудитории, но не поддерживает ложные утверждения"),
    Option("firm", "Твёрдая", "уверенно и недвусмысленно, без угроз и оскорблений"),
)


def _find(options: tuple[Option, ...], code: str | None) -> Option | None:
    return next((o for o in options if o.code == code), None) if code else None


def find_audience(code: str | None) -> Option | None:
    return _find(AUDIENCES, code)


def find_channel(code: str | None) -> Option | None:
    return _find(CHANNELS, code)


def find_tone(code: str | None) -> Option | None:
    return _find(TONES, code)
