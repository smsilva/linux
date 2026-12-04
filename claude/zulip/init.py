# Creates the PoC's organization, the owner's user and agents-bot; idempotent.
# Run inside the zulip container by `zulip-agents init` (manage.py shell < init.py);
# prints ZULIP_* lines that become ~/.config/zulip-agents/env.
import os
import secrets

from zerver.actions.create_realm import do_create_realm
from zerver.actions.create_user import do_create_user
from zerver.models import Realm, UserProfile

owner_email = os.environ.get("ZULIP_OWNER_EMAIL", "owner@example.com")
owner_name = os.environ.get("ZULIP_OWNER_NAME", "Owner")
bot_email = "agents-bot@example.com"

realm = Realm.objects.filter(string_id="").first()
if realm is None:
    realm = do_create_realm(string_id="", name="Agents")

owner = UserProfile.objects.filter(realm=realm, delivery_email__iexact=owner_email).first()
password = ""
if owner is None:
    password = secrets.token_urlsafe(18)
    owner = do_create_user(owner_email, password, realm, owner_name,
                           role=UserProfile.ROLE_REALM_OWNER, acting_user=None)

bot = UserProfile.objects.filter(realm=realm, delivery_email__iexact=bot_email).first()
if bot is None:
    bot = do_create_user(bot_email, None, realm, "agents-bot",
                         bot_type=UserProfile.DEFAULT_BOT, bot_owner=owner, acting_user=owner)

print(f"ZULIP_EMAIL={bot.delivery_email}")
print(f"ZULIP_API_KEY={bot.api_key}")
print(f"ZULIP_OWNER_ID={owner.id}")
print(f"ZULIP_OWNER_EMAIL={owner.delivery_email}")
if password:
    print(f"ZULIP_OWNER_PASSWORD={password}")
