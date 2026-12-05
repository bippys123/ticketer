import os
import json
import asyncio
import urllib.parse
import aiohttp
from aiohttp import web
import discord
from discord.ext import commands, tasks
from discord import ui, app_commands

TOKEN = os.environ.get("TOKEN", "").strip()
CLIENT_ID = os.environ.get("CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("CLIENT_SECRET", "").strip()
RENDER_URL = os.environ.get("RENDER_URL", "").strip().rstrip("/")

STAFF_ROLE_ID = int(os.environ.get("STAFF_ROLE_ID", 0))
APPROVED_ROLE_ID = int(os.environ.get("APPROVED_ROLE_ID", 0))
APPLICATIONS_CATEGORY_ID = int(os.environ.get("APPLICATIONS_CATEGORY_ID", 0))
SERVER_LOGS_CHANNEL_ID = int(os.environ.get("SERVER_LOGS_CHANNEL_ID", 0))

REDIRECT_URI = "https://" + "ticketer-qtev" + ".onrender.com" + "/callback"
TOKENS_FILE = "user_tokens.json"


def load_tokens() -> dict:
    if os.path.exists(TOKENS_FILE):
        with open(TOKENS_FILE, "r") as f:
            return json.load(f)
    return {}


def save_user_token(user_id: str, data: dict):
    tokens = load_tokens()
    tokens[user_id] = data
    with open(TOKENS_FILE, "w") as f:
        json.dump(tokens, f, indent=2)


async def fetch_user_guilds(access_token: str) -> tuple[list[str], str]:
    if not access_token:
        return [], "No access token saved"
    headers = {"Authorization": f"Bearer {access_token}"}
    api_guilds = "https://discord.com" + "/api/v10" + "/users/@me/guilds"
    async with aiohttp.ClientSession() as session:
        async with session.get(api_guilds, headers=headers) as resp:
            if resp.status == 200:
                guilds = await resp.json()
                return [g["name"] for g in guilds], "OK"
            err_text = await resp.text()
            return [], f"HTTP {resp.status}: {err_text[:150]}"


async def handle_home(request):
    return web.Response(text="Enlist Bot is online and running!")


async def handle_callback(request):
    code = request.query.get("code")
    if not code:
        return web.Response(text="Missing authorization code.", status=400)

    data = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    api_token = "https://discord.com" + "/api/v10/oauth2/token"
    api_me = "https://discord.com" + "/api/v10/users/@me"

    async with aiohttp.ClientSession() as session:
        async with session.post(api_token, data=data, headers=headers) as resp:
            token_json = await resp.json()
            if resp.status != 200:
                return web.Response(text=f"OAuth2 Error: {token_json}", status=400)

        access_token = token_json["access_token"]
        refresh_token = token_json.get("refresh_token")

        auth_headers = {"Authorization": f"Bearer {access_token}"}
        async with session.get(api_me, headers=auth_headers) as user_resp:
            user_json = await user_resp.json()
            user_id = str(user_json["id"])
            username = user_json["username"]

    result = await fetch_user_guilds(access_token)
    guilds = result[0] if isinstance(result, tuple) else (result or [])
    save_user_token(user_id, {
        "username": username,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "guilds": guilds
    })


    return web.Response(
        text="Verification complete! You may now close this tab, return to Discord, and click Enlist / Apply again.",
        content_type="text/plain"
    )


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_home)
    app.router.add_get("/callback", handle_callback)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"Web server listening on port {port}")


class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        self.add_view(EnlistView())
        self.add_view(StepTwoView())
        self.add_view(ReviewView())
        await self.tree.sync()
        await start_web_server()

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id})")
        if not daily_server_check.is_running():
            daily_server_check.start()


bot = Bot()

class EnlistView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="Enlist / Apply", style=discord.ButtonStyle.green, custom_id="enlist_button")
    async def enlist_button(self, interaction: discord.Interaction, button: ui.Button):
        try:
            tokens = load_tokens()
            user_id = str(interaction.user.id)

            if user_id not in tokens:
                params = urllib.parse.urlencode({
                    "client_id": "1572411343460507788",
                    "response_type": "code",
                    "redirect_uri": REDIRECT_URI,
                    "scope": "identify guilds",
                })
                oauth_url = "https://discord.com" + "/oauth2/authorize?" + params

                view = StepTwoView(oauth_url)
                await interaction.response.send_message(
                    "**Step 1:** Click **1. Verify Servers** below and authorize in your browser.\n"
                    "**Step 2:** Come back here and click **2. Fill Out Application**.",
                    view=view,
                    ephemeral=True
                )
                return

            await interaction.response.send_modal(ApplicationModal())
        except Exception as e:
            print(f"Enlist button error: {e}")
            if not interaction.response.is_done():
                await interaction.response.send_message(f"Error: {e}", ephemeral=True)
                
class StepTwoView(ui.View):
    def __init__(self, oauth_url: str = "https://discord.com"):
        super().__init__(timeout=None)
        self.add_item(ui.Button(label="1. Verify Servers", url=oauth_url, row=0))

    @ui.button(label="2. Fill Out Application", style=discord.ButtonStyle.green, custom_id="step_two_apply", row=1)
    async def open_app_button(self, interaction: discord.Interaction, button: ui.Button):
        try:
            tokens = load_tokens()
            if str(interaction.user.id) not in tokens:
                await interaction.response.send_message(
                    "⚠️ Please click **1. Verify Servers** first (or click **Enlist / Apply** again to get a fresh verification link).",
                    ephemeral=True
                )
                return

            await interaction.response.send_modal(ApplicationModal())
        except Exception as e:
            print(f"Step 2 error: {e}")
            if not interaction.response.is_done():
                await interaction.response.send_message(f"Error opening form: `{e}`", ephemeral=True)


class ApplicationModal(ui.Modal, title="Server Enlistment Application"):
    ign = ui.TextInput(label="1. What is your GeoFs acid?", placeholder="Enter your GeoFS acid. If you don't have one, make one.", required=True)
    age = ui.TextInput(label="2. Have you been trained in GMRP before?", placeholder="If yes, please list which force you are in.", max_length=30, required=True)
    timezone = ui.TextInput(label="3. What are your prior experiences in GMRP?", placeholder="Include when you started.", max_length=30, required=True)
    referral = ui.TextInput(label="4. What forces are you in?", placeholder="If you are in a force, please state what role you are.", max_length=100, required=True)
    reason = ui.TextInput(
        label="5. Why do you want to join?",
        style=discord.TextStyle.paragraph,
        placeholder="Tell us a bit about yourself and your experience...",
        required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            guild = interaction.guild or bot.get_guild(interaction.guild_id)
            if not guild:
                await interaction.followup.send("⚠️ Please submit this application inside the server, not in DMs.", ephemeral=True)
                return

            staff_role = guild.get_role(STAFF_ROLE_ID)
            category = guild.get_channel(APPLICATIONS_CATEGORY_ID)
            bot_member = guild.me or guild.get_member(bot.user.id)

            clean_name = "".join(c for c in interaction.user.name.lower() if c.isalnum()) or "user"
            channel_name = f"application-{clean_name}"

            overwrites = {}
            if guild.default_role:
                overwrites[guild.default_role] = discord.PermissionOverwrite(view_channel=False)
            if interaction.user:
                overwrites[interaction.user] = discord.PermissionOverwrite(view_channel=False)
            if bot_member:
                overwrites[bot_member] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
            if staff_role:
                overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

            app_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                topic=f"Applicant ID: {interaction.user.id}"
            )

            tokens = load_tokens()
            user_data = tokens.get(str(interaction.user.id), {})
            result = await fetch_user_guilds(user_data.get("access_token", ""))
            if isinstance(result, tuple):
                guilds_list, status_msg = result
            else:
                guilds_list, status_msg = (result or []), "OK"

            if not guilds_list:
                guilds_list = user_data.get("guilds", [])

            if guilds_list and isinstance(guilds_list[0], list):
                guilds_list = guilds_list[0]
            servers_text = ", ".join(str(g) for g in guilds_list) if guilds_list else f"None ({status_msg})"

            
            servers_text = ", ".join(guilds_list) if guilds_list else f"None ({status_msg})"
            if len(servers_text) > 1000:
                servers_text = servers_text[:995] + "..."

            embed = discord.Embed(
                title=f"New Application: {interaction.user.display_name}",
                description=f"**Applicant:** {interaction.user.mention} (`{interaction.user.id}`)",
                color=discord.Color.blue()
            )
            embed.add_field(name=self.ign.label, value=self.ign.value, inline=True)
            embed.add_field(name=self.age.label, value=self.age.value, inline=True)
            embed.add_field(name=self.timezone.label, value=self.timezone.value, inline=True)
            embed.add_field(name=self.referral.label, value=self.referral.value, inline=False)
            embed.add_field(name=self.reason.label, value=self.reason.value, inline=False)
            embed.add_field(name=f"All Servers User Is In ({len(guilds_list)})", value=servers_text, inline=False)


            mention_text = staff_role.mention if staff_role else "@here"
            await app_channel.send(content=mention_text, embed=embed, view=ReviewView())
            await interaction.followup.send(
                "✅ Your application has been submitted! Staff will review it shortly.",
                ephemeral=True
            )
        except Exception as e:
            print(f"Modal submit error: {e}")
            await interaction.followup.send(f"⚠️ Submit Error: `{e}`", ephemeral=True)

class ReviewView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    def get_applicant_id(self, channel: discord.TextChannel) -> int | None:
        if channel.topic and "Applicant ID:" in channel.topic:
            return int(channel.topic.split("Applicant ID:")[1].strip())
        return None

        @ui.button(label="Admit", style=discord.ButtonStyle.success, custom_id="admit_app")
        async def admit_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()
        step = "Starting"
        try:
            applicant_id = self.get_applicant_id(interaction.channel)
            member = interaction.guild.get_member(applicant_id)
            approved_role = interaction.guild.get_role(APPROVED_ROLE_ID)

            target_id = int(os.environ.get("MAIN_CHANNEL_ID", "0").strip())
            target_channel = None

            target_guild = bot.get_guild(target_id)
            if target_guild:
                target_channel = target_guild.system_channel or (target_guild.text_channels[0] if target_guild.text_channels else None)
            elif target_id:
                target_channel = bot.get_channel(target_id)
                if not target_channel:
                    try:
                        target_channel = await bot.fetch_channel(target_id)
                    except Exception:
                        target_channel = None

            if not target_channel:
                await interaction.followup.send(
                    f"Could not find the destination server (`MAIN_CHANNEL_ID={target_id}`). Make sure Ticketer is invited to the second server and the ID is correct.",
                    ephemeral=True
                )
                return

            if target_channel.guild.id == interaction.guild.id:
                await interaction.followup.send(
                    f"Setup Error: `MAIN_CHANNEL_ID` (`{target_id}`) belongs to **{interaction.guild.name}** (this application server). Replace it in Render with an ID from your **other** server!",
                    ephemeral=True
                )
                return

            step = f"Creating invite in #{target_channel.name} ({target_channel.guild.name})"
            invite = await target_channel.create_invite(max_age=86400, max_uses=1, unique=True)
            invite_text = f"\nHere is your personal 1-use invite link to **{target_channel.guild.name}** (valid for 24 hours): {invite.url}"

            if member:
                if approved_role and approved_role != interaction.guild.default_role:
                    step = f"Assigning role '{approved_role.name}' in {interaction.guild.name}"
                    await member.add_roles(approved_role)
                try:
                    await member.send(
                        f"Congratulations! Your application has been **approved**!{invite_text}"
                    )
                except discord.Forbidden:
                    pass

            step = "Closing/deleting ticket channel"
            await interaction.followup.send(f"Application **admitted** by {interaction.user.mention}. Closing channel in 5 seconds...")
            await asyncio.sleep(5)
            await interaction.channel.delete()
        except Exception as e:
            print(f"Admit button error at [{step}]: {e}")
            await interaction.followup.send(f"Admit Error at **{step}**: `{e}`", ephemeral=True)


    @ui.button(label="Deny", style=discord.ButtonStyle.danger, custom_id="deny_app")
    async def deny_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()
        try:
            applicant_id = self.get_applicant_id(interaction.channel)
            member = interaction.guild.get_member(applicant_id)

            if member:
                try:
                    await member.send(f"Your application to **{interaction.guild.name}** has been **denied**.")
                except discord.Forbidden:
                    pass

            await interaction.followup.send(f"Application **denied** by {interaction.user.mention}. Closing channel in 5 seconds...")
            await asyncio.sleep(5)
            await interaction.channel.delete()
        except Exception as e:
            print(f"Deny button error: {e}")
            await interaction.followup.send(f"Deny Error: `{e}`", ephemeral=True)


@bot.tree.command(name="enlist", description="Post the server enlistment application panel in this channel.")
@app_commands.default_permissions(administrator=True)
async def enlist_command(interaction: discord.Interaction):
    embed = discord.Embed(
        title="Server Enlistment",
        description="Click the button below to verify and fill out an application to join the server.",
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed, view=EnlistView())


@tasks.loop(hours=24)
async def daily_server_check():
    log_channel = bot.get_channel(SERVER_LOGS_CHANNEL_ID)
    if not log_channel:
        return

    tokens = load_tokens()
    if not tokens:
        return

    report_lines = []    
    
    for user_id, info in tokens.items():
        guilds, _ = await fetch_user_guilds(info.get("access_token", ""))
        if guilds:
            info["guilds"] = guilds
            save_user_token(user_id, info)
        else:
            guilds = info.get("guilds", [])


        report_lines.append(f"- **{info.get('username', user_id)}** (`{user_id}`): {', '.join(guilds) if guilds else 'None'}")

    embed = discord.Embed(
        title="Daily Member Full-Server Report",
        description="\n".join(report_lines)[:4000],
        color=discord.Color.orange(),
        timestamp=discord.utils.utcnow()
    )
    await log_channel.send(embed=embed)


@daily_server_check.before_loop
async def before_daily_server_check():
    await bot.wait_until_ready()


bot.run(TOKEN)
