"""One-time author announcements shown in the message center."""
from lcsc3d.core.i18n import render, text as ui_text

AUTHOR_NOTE_ID = 'author-note-winter-solstice-2026'
AUTHOR_NOTE_TITLE = '作者的话'
AUTHOR_NOTE_MESSAGE = ('感谢大家下载使用 LC-Lib Conversion Tools。岁逢冬至，终藏之气至此而极，阳气自此渐生。'
                       '愿你在忙碌的设计与调试之余，生活顺心，身体健康，冬至安康！')


def deliver_author_note(history):
    return history.deliver_announcement(AUTHOR_NOTE_ID, render(ui_text(AUTHOR_NOTE_TITLE)),
                                        render(ui_text(AUTHOR_NOTE_MESSAGE)))