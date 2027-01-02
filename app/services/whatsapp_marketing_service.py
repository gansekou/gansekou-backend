import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.marketing_publication import MarketingConsent, MarketingPublication
from app.models.marketing_channel import (
    MarketingChannelLead,
    MarketingChannelMessage,
)
from app.services.marketing_ai_service import marketing_ai_service
from app.services.marketing_catalog_service import marketing_catalog_service
from app.services.marketing_context_service import build_context
from app.services.marketing_knowledge_service import marketing_knowledge_service
from app.services.marketing_subscription_service import marketing_subscription_service
from app.services.telegram_marketing_service import telegram_marketing_service


logger = logging.getLogger("uvicorn.error")


class WhatsAppMarketingService:
    CHANNEL = "WHATSAPP"
    GRAPH_BASE_URL = "https://graph.facebook.com"

    def is_configured(self) -> bool:
        return bool(
            settings.WHATSAPP_CLOUD_API_ACCESS_TOKEN
            and settings.WHATSAPP_CLOUD_API_PHONE_NUMBER_ID
            and settings.WHATSAPP_CLOUD_API_APP_SECRET
            and settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN
        )

    def is_meta_page_configured(self) -> bool:
        return bool(settings.META_PAGE_ID and settings.META_PAGE_ACCESS_TOKEN)

    @staticmethod
    def _message_text(message: dict) -> tuple[str | None, str]:
        kind = message.get("type", "unknown")
        if kind == "text":
            return (message.get("text") or {}).get("body"), "text"
        if kind == "button":
            return (message.get("button") or {}).get("text"), "button"
        if kind == "interactive":
            interactive = message.get("interactive") or {}
            button = interactive.get("button_reply") or {}
            listed = interactive.get("list_reply") or {}
            return button.get("title") or listed.get("title"), "interactive"
        return None, kind

    @staticmethod
    def _profile_name(value: dict) -> str | None:
        profile = value.get("profile") or {}
        name = profile.get("name") or value.get("name") or value.get("username")
        return name.strip()[:200] if isinstance(name, str) and name.strip() else None

    async def send_text(
        self, recipient: str, text: str, channel: str = "WHATSAPP",
    ) -> dict:
        version = settings.WHATSAPP_CLOUD_API_VERSION.strip()

        if channel == "WHATSAPP":
            if not self.is_configured():
                raise RuntimeError("WhatsApp Cloud API n'est pas configurée.")
            url = (
                f"{self.GRAPH_BASE_URL}/{version}/"
                f"{settings.WHATSAPP_CLOUD_API_PHONE_NUMBER_ID}/messages"
            )
            headers = {
                "Authorization": f"Bearer {settings.WHATSAPP_CLOUD_API_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            }
            payload = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "text",
                "text": {"preview_url": False, "body": text[:4096]},
            }
        elif channel in {"MESSENGER", "INSTAGRAM"}:
            if not self.is_meta_page_configured():
                raise RuntimeError("Les identifiants Meta Page ne sont pas configurés.")
            url = (
                f"{self.GRAPH_BASE_URL}/{version}/"
                f"{settings.META_PAGE_ID}/messages"
            )
            headers = {
                "Authorization": f"Bearer {settings.META_PAGE_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            }
            payload = {
                "recipient": {"id": recipient},
                "messaging_type": "RESPONSE",
                "message": {"text": text[:2000]},
            }
        elif channel == "FACEBOOK":
            if not self.is_meta_page_configured():
                raise RuntimeError("Les identifiants Meta Page ne sont pas configurés.")
            url = f"{self.GRAPH_BASE_URL}/{version}/{recipient}/comments"
            headers = {
                "Authorization": f"Bearer {settings.META_PAGE_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            }
            payload = {"message": text[:8000]}
        else:
            raise ValueError(f"Canal Meta non pris en charge : {channel}")

        async with httpx.AsyncClient(timeout=25.0) as client:
            response = await client.post(url, headers=headers, json=payload)
            if response.is_error:
                logger.error(
                    "[GANSEKOU %s] Meta send failed: status=%s body=%s",
                    channel, response.status_code, response.text[:1000],
                )
            response.raise_for_status()
            return response.json()

    async def process_webhook_payload(self, db: Session, payload: dict) -> dict:
        object_type = payload.get("object")
        processed = 0
        duplicates = 0
        ignored = 0
        status_updates = 0

        if object_type == "whatsapp_business_account":
            if not settings.MARKETING_WHATSAPP_ENABLED:
                return {"ok": True, "received": True, "marketing_disabled": True}

            for entry in payload.get("entry") or []:
                for change in entry.get("changes") or []:
                    value = change.get("value") or {}
                    metadata = value.get("metadata") or {}
                    phone_id = metadata.get("phone_number_id")
                    if (
                        phone_id
                        and str(phone_id) != str(settings.WHATSAPP_CLOUD_API_PHONE_NUMBER_ID)
                    ):
                        ignored += 1
                        continue

                    for delivery in value.get("statuses") or []:
                        provider_id = delivery.get("id")
                        delivery_status = delivery.get("status")
                        if not provider_id or delivery_status not in {
                            "sent", "delivered", "read", "failed",
                        }:
                            ignored += 1
                            continue
                        publication = (
                            db.query(MarketingPublication)
                            .filter_by(
                                channel="WHATSAPP",
                                provider_publication_id=provider_id,
                            )
                            .first()
                        )
                        if publication is None:
                            ignored += 1
                            continue
                        metrics = dict(publication.metrics or {})
                        receipt = dict(metrics.get("whatsapp_delivery") or {})
                        receipt["status"] = delivery_status
                        timestamp = delivery.get("timestamp")
                        if timestamp:
                            try:
                                receipt[f"{delivery_status}_at"] = datetime.fromtimestamp(
                                    int(timestamp), timezone.utc,
                                ).isoformat()
                            except (TypeError, ValueError, OverflowError):
                                pass
                        if delivery.get("errors"):
                            receipt["errors"] = delivery["errors"]
                        if delivery.get("conversation"):
                            receipt["conversation"] = delivery["conversation"]
                        metrics["whatsapp_delivery"] = receipt
                        publication.metrics = metrics
                        if delivery_status == "failed":
                            publication.status = "FAILED"
                            publication.last_error = str(delivery.get("errors") or "WhatsApp delivery failed")[:1000]
                        db.commit()
                        status_updates += 1

                    contacts = {
                        str(item.get("wa_id")): item
                        for item in (value.get("contacts") or [])
                        if item.get("wa_id")
                    }
                    for message in value.get("messages") or []:
                        text, message_type = self._message_text(message)
                        outcome = await self._process_inbound(
                            db=db,
                            channel="WHATSAPP",
                            sender=message.get("from"),
                            provider_id=message.get("id"),
                            text=text,
                            message_type=message_type,
                            contact=contacts.get(str(message.get("from")), {}),
                            raw_payload=message,
                        )
                        processed += outcome == "processed"
                        duplicates += outcome == "duplicate"
                        ignored += outcome == "ignored"

        elif object_type in {"page", "instagram"}:
            channel = "MESSENGER" if object_type == "page" else "INSTAGRAM"
            enabled = (
                (
                    settings.MARKETING_MESSENGER_ENABLED
                    or settings.MARKETING_FACEBOOK_ENABLED
                )
                if channel == "MESSENGER"
                else settings.MARKETING_INSTAGRAM_ENABLED
            )
            if not enabled:
                return {
                    "ok": True, "received": True,
                    "channel": channel, "marketing_disabled": True,
                }
            if not self.is_meta_page_configured():
                return {
                    "ok": True, "received": True,
                    "channel": channel, "configuration_missing": True,
                }

            for entry in payload.get("entry") or []:
                events = list(entry.get("messaging") or [])
                if channel == "INSTAGRAM":
                    for change in entry.get("changes") or []:
                        if change.get("field") == "messages":
                            events.append(change.get("value") or {})

                for event in events:
                    if channel == "MESSENGER" and not settings.MARKETING_MESSENGER_ENABLED:
                        ignored += 1
                        continue
                    message = event.get("message") or {}
                    if message.get("is_echo") or event.get("is_self"):
                        ignored += 1
                        continue

                    sender_data = event.get("sender") or {}
                    sender = sender_data.get("id")
                    provider_id = message.get("mid") or event.get("mid")
                    text = message.get("text")
                    message_type = "text" if isinstance(text, str) else "unsupported"

                    postback = event.get("postback") or {}
                    if not text and postback:
                        text = postback.get("title") or postback.get("payload")
                        message_type = "postback"

                    outcome = await self._process_inbound(
                        db=db,
                        channel=channel,
                        sender=sender,
                        provider_id=provider_id,
                        text=text,
                        message_type=message_type,
                        contact=sender_data,
                        raw_payload=event,
                    )
                    processed += outcome == "processed"
                    duplicates += outcome == "duplicate"
                    ignored += outcome == "ignored"

                # Les commentaires publics Facebook sont un flux distinct
                # des messages privés Messenger.
                if channel == "MESSENGER" and settings.MARKETING_FACEBOOK_ENABLED:
                    for change in entry.get("changes") or []:
                        if change.get("field") != "feed":
                            continue
                        value = change.get("value") or {}
                        if value.get("item") != "comment" or value.get("verb") != "add":
                            continue
                        author = value.get("from") or {}
                        if not author.get("id") or str(author.get("id")) == str(entry.get("id")):
                            ignored += 1
                            continue
                        comment_id = value.get("comment_id") or value.get("id")
                        outcome = await self._process_inbound(
                            db=db,
                            channel="FACEBOOK",
                            sender=author.get("id"),
                            provider_id=comment_id,
                            text=value.get("message"),
                            message_type="comment",
                            contact=author,
                            raw_payload={
                                **value,
                                "comment_id": comment_id,
                                "post_id": value.get("post_id"),
                            },
                            conversation_id=value.get("post_id"),
                        )
                        processed += outcome == "processed"
                        duplicates += outcome == "duplicate"
                        ignored += outcome == "ignored"
        else:
            return {"ok": True, "ignored": "unsupported_object"}

        return {
            "ok": True,
            "received": True,
            "processed": processed,
            "duplicates": duplicates,
            "ignored": ignored,
            "status_updates": status_updates,
        }

    async def _handle_whatsapp_opt_out(
        self,
        db: Session,
        lead: MarketingChannelLead,
        inbound: MarketingChannelMessage,
        sender: str,
        provider_id: str,
        text: str,
    ) -> bool:
        if text.strip().lower() not in {
            "stop", "stop all", "unsubscribe", "cancel",
            "arret", "arrêt", "désabonner", "desabonner",
        }:
            return False

        db.add(MarketingConsent(
            channel="WHATSAPP",
            external_user_id=sender,
            purpose="MARKETING",
            status="REVOKED",
            source="WHATSAPP_KEYWORD",
            idempotency_key=f"whatsapp:{provider_id}:marketing-optout",
            evidence={
                "provider_message_id": provider_id,
                "keyword": text.strip(),
            },
        ))
        inbound.delivery_status = "PROCESSED"
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            inbound = (
                db.query(MarketingChannelMessage)
                .filter_by(channel="WHATSAPP", provider_message_id=provider_id)
                .first()
            )
            if inbound is not None:
                inbound.delivery_status = "PROCESSED"
                db.commit()

        try:
            await self.send_text(
                sender,
                "Votre désinscription des messages marketing GANSEKOU est prise en compte. Vous ne recevrez plus nos campagnes WhatsApp.",
                channel="WHATSAPP",
            )
        except Exception:
            logger.exception(
                "[GANSEKOU WHATSAPP] Opt-out confirmation failed for lead=%s",
                lead.id,
            )
        return True

    async def _process_inbound(
        self,
        db: Session,
        channel: str,
        sender: str | None,
        provider_id: str | None,
        text: str | None,
        message_type: str,
        contact: dict,
        raw_payload: dict,
        conversation_id: str | None = None,
    ) -> str:
        if not isinstance(provider_id, str) or not isinstance(sender, str):
            return "ignored"

        existing = (
            db.query(MarketingChannelMessage)
            .filter_by(channel=channel, provider_message_id=provider_id)
            .first()
        )
        if existing:
            if existing.delivery_status == "PROCESSED":
                return "duplicate"
            if existing.delivery_status == "IGNORED":
                return "ignored"
            inbound = existing
            lead = existing.lead
            if not isinstance(text, str) or not text.strip():
                inbound.delivery_status = "IGNORED"
                db.commit()
                return "ignored"
            if channel == "WHATSAPP" and await self._handle_whatsapp_opt_out(
                db, lead, inbound, sender, provider_id, text.strip(),
            ):
                return "processed"
            try:
                await self._answer_text_message(db, lead, inbound, text.strip())
                return "processed"
            except Exception:
                db.rollback()
                logger.exception("[GANSEKOU %s] Retry processing failed", channel)
                return "ignored"

        lead = (
            db.query(MarketingChannelLead)
            .filter_by(channel=channel, external_user_id=sender)
            .first()
        )
        if lead is None:
            lead = MarketingChannelLead(
                channel=channel,
                external_user_id=sender,
                external_conversation_id=conversation_id or sender,
                display_name=self._profile_name(contact),
                username=contact.get("username"),
                status="NEW",
            )
            db.add(lead)
            db.flush()
        else:
            lead.display_name = self._profile_name(contact) or lead.display_name
            lead.username = contact.get("username") or lead.username
            if conversation_id:
                lead.external_conversation_id = conversation_id

        lead.last_message_at = datetime.now(timezone.utc)
        inbound = MarketingChannelMessage(
            channel=channel,
            provider_message_id=provider_id,
            lead=lead,
            direction="INBOUND",
            message_type=message_type,
            message_text=text,
            delivery_status="RECEIVED",
            payload=raw_payload,
        )
        db.add(inbound)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return "duplicate"

        if not isinstance(text, str) or not text.strip():
            inbound.delivery_status = "IGNORED"
            db.commit()
            return "ignored"


        if channel == "WHATSAPP" and await self._handle_whatsapp_opt_out(
            db, lead, inbound, sender, provider_id, text.strip(),
        ):
            return "processed"

        try:
            await self._answer_text_message(db, lead, inbound, text.strip())
            return "processed"
        except Exception:
            db.rollback()
            logger.exception("[GANSEKOU %s] Message processing failed", channel)
            return "ignored"

    async def _answer_text_message(
        self,
        db: Session,
        lead: MarketingChannelLead,
        inbound: MarketingChannelMessage,
        user_message: str,
    ) -> None:
        # Reuse the exact qualification and handoff rules already used by Telegram.
        from app.api.routes.marketing import (
            marketing_accepts_human_handoff,
            marketing_has_premium_intent,
            marketing_requires_human,
            build_catalog_reply,
        )

        previous_messages = (
            db.query(MarketingChannelMessage)
            .filter(
                MarketingChannelMessage.lead_id == lead.id,
                MarketingChannelMessage.id != inbound.id,
            )
            .order_by(MarketingChannelMessage.received_at.desc())
            .limit(12)
            .all()
        )
        previous_messages.reverse()

        previous_assistant_reply = None
        for item in reversed(previous_messages):
            if item.direction == "OUTBOUND" and item.message_text:
                previous_assistant_reply = item.message_text
                break
            if item.direction == "INBOUND" and isinstance(item.payload, dict):
                previous_assistant_reply = item.payload.get("assistant_reply")
                if previous_assistant_reply:
                    break

        accepted_handoff = marketing_accepts_human_handoff(
            user_message, previous_assistant_reply,
        )
        language = (
            "en" if (lead.language_code or "").lower().startswith("en") else "fr"
        )

        inbound_history = [
            item.message_text
            for item in previous_messages
            if item.direction == "INBOUND" and item.message_text
        ]
        subject_names = marketing_catalog_service.subject_names(db)
        context = build_context(inbound_history, subject_names)
        context.update(user_message, subject_names)
        inbound.payload = {
            **(inbound.payload or {}),
            "prospect_context": context.as_dict(),
        }
        db.commit()

        reply = ""
        if user_message.lower().startswith(("bonjour", "/start", "salut", "hello")) and len(user_message) < 45 and not previous_messages:
            reply = (
                "Bienvenue chez GANSEKOU ! 🎓\n\n"
                "Je suis l'assistant commercial de GANSEKOU. "
                "Je peux vous aider à découvrir nos livres, cours, exercices "
                "et sujets disponibles.\n\nQue recherchez-vous aujourd'hui ?"
                if language == "fr"
                else
                "Welcome to GANSEKOU! 🎓\n\n"
                "I am GANSEKOU's commercial assistant. I can help you discover "
                "our books, courses, exercises and exam papers. What are you looking for?"
            )
        elif user_message.startswith("/premium") or marketing_has_premium_intent(user_message):
            lead.status = "INTERESTED_PREMIUM"
            db.commit()
            reply = marketing_subscription_service.build_offers_message(db, language)
            reply += "\n\n" + marketing_subscription_service.SUBSCRIPTION_URL
        elif user_message.startswith("/catalog"):
            reply = build_catalog_reply(db, context, language)
        elif marketing_requires_human(user_message) or accepted_handoff:
            lead.status = "NEEDS_HUMAN"
            db.commit()
            profile = context.summary() or "non renseigné"
            admin_text = (
                "🔔 DEMANDE DE CONSEILLER - GANSEKOU\n\n"
                f"Canal : {lead.channel}\nProspect : {lead.display_name or 'Non renseigné'}\n"
                f"Identifiant : {lead.external_user_id}\nProfil : {profile}\n\n"
                f"Message : {user_message}\nStatut : NEEDS_HUMAN"
            )
            notified = False
            try:
                if telegram_marketing_service.admin_chat_ids():
                    result = await telegram_marketing_service.notify_marketing_admins(admin_text)
                    notified = bool(result.get("ok"))
            except Exception:
                logger.exception("[GANSEKOU WHATSAPP] Admin notification failed")

            if lead.channel == "FACEBOOK":
                reply = (
                    "Merci pour votre message. Pour protéger vos informations, "
                    "écrivez-nous en privé afin que notre équipe puisse vous aider."
                )
            elif language == "en":
                reply = (
                    "Thank you. Your request has been forwarded to the GANSEKOU team."
                    if notified else
                    "Your request is recorded. The team notification is not confirmed yet."
                )
            else:
                reply = (
                    "Merci. Votre demande a été transmise à l'équipe GANSEKOU."
                    if notified else
                    "Votre demande est enregistrée. La notification de l'équipe n'est pas encore confirmée."
                )
        else:
            catalog_items = marketing_catalog_service.search_for_prospect(
                db=db, context=context, message=user_message, language=language, limit=10,
            )
            plans = marketing_knowledge_service.offers(db)
            history = []
            for item in previous_messages:
                if item.message_text:
                    history.append({
                        "role": "user" if item.direction == "INBOUND" else "assistant",
                        "content": item.message_text,
                    })
            if not marketing_ai_service.is_configured():
                reply = (
                    "Notre assistant IA est momentanément indisponible. Veuillez réessayer."
                    if language == "fr"
                    else "Our AI assistant is temporarily unavailable. Please try again."
                )
            else:
                reply = await marketing_ai_service.generate_reply(
                    user_message=user_message,
                    catalog_items=catalog_items,
                    language=language,
                    subscription_plans=plans,
                    conversation_history=history,
                    prospect_context=context.as_dict(),
                    knowledge=marketing_knowledge_service.build(db, context, language),
                )

        sent = False
        provider_reply_id = None
        try:
            recipient = (
                (inbound.payload or {}).get("comment_id")
                if lead.channel == "FACEBOOK"
                else lead.external_user_id
            )
            result = await self.send_text(
                recipient, reply, channel=lead.channel,
            )
            messages = result.get("messages") or []
            provider_reply_id = (
                messages[0].get("id")
                if messages
                else result.get("message_id") or result.get("id")
            )
            sent = bool(provider_reply_id)
        except Exception:
            logger.exception("[GANSEKOU WHATSAPP] Reply send failed for lead=%s", lead.id)

        inbound.payload = {
            **(inbound.payload or {}),
            "assistant_reply": reply,
            "assistant_sent": sent,
        }
        inbound.delivery_status = "PROCESSED"
        db.add(MarketingChannelMessage(
            channel=lead.channel,
            provider_message_id=provider_reply_id or f"local:{inbound.id}",
            lead=lead,
            direction="OUTBOUND",
            message_type="text",
            message_text=reply,
            delivery_status="SENT" if sent else "FAILED",
            payload={"in_reply_to": provider_id if (provider_id := inbound.provider_message_id) else None},
        ))
        db.commit()


whatsapp_marketing_service = WhatsAppMarketingService()
