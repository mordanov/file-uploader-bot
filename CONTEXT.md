# File Uploader Bot

This context is the Telegram-based file archive bot, extended with private Gmail monitoring, translation, and read-only search.

## Language

**Mailbox ID**:
A stable lowercase identifier such as `vera` or `tamara` that names a configured Gmail mailbox independently of its email address.
_Avoid_: account index, mailbox number

**Notification chat**:
The single Telegram chat that receives forwarded Gmail messages and is permitted to run Gmail search commands.
_Avoid_: source chat, target user

**Source language**:
The globally configured expected language of incoming email bodies, currently `es`.
_Avoid_: target language, Telegram language

**Target language**:
The language selected and persisted per Telegram chat for bot messages and email translations.
_Avoid_: source language, Telegram UI language setting

**Mailbox refresh token**:
A user-delegated OAuth secret for one mailbox, supplied through that mailbox's `.env` variable and never stored in PostgreSQL or logged.
_Avoid_: access token, OAuth client secret
