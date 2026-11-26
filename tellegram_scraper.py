import csv
import json
import asyncio
from datetime import datetime
from telethon import TelegramClient
from telethon.tl.types import MessageMediaPhoto, MessageMediaDocument


# ============ CONFIGURATION ============
API_ID = 'your_api_id'          # Replace with your API ID
API_HASH = 'your_api_hash'      # Replace with your API hash
PHONE_NUMBER = '+1234567890'     # Your phone number with country code

# Channel username(s) to scrape (without @)
CHANNELS = ['sakanaai', 'telegram']  # Add more channels as needed

# Output format: 'csv' or 'json'
OUTPUT_FORMAT = 'csv'

# Limit number of messages per channel (None for all)
MESSAGE_LIMIT = 100

# Date range (optional) - format: 'YYYY-MM-DD'
SINCE_DATE = None  # e.g., '2024-01-01'
UNTIL_DATE = None  # e.g., '2024-12-31'


# ============ HELPER FUNCTIONS ============

def get_output_filename(channel_username, fmt):
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f"{channel_username}_{timestamp}.{fmt}"


def save_to_csv(messages, filename):
    if not messages:
        print(f"No messages to save for {filename}")
        return
    
    fieldnames = [
        'message_id', 'date', 'sender_id', 'sender_username',
        'text', 'media_type', 'views', 'forwards', 'replies',
        'post_url', 'is_pinned', 'edit_date'
    ]
    
    with open(filename, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(messages)
    
    print(f"Saved {len(messages)} messages to {filename}")


def save_to_json(messages, filename):
    if not messages:
        print(f"No messages to save for {filename}")
        return
    
    # Convert datetime objects to strings for JSON serialization
    for msg in messages:
        for key in ['date', 'edit_date']:
            if msg.get(key):
                msg[key] = str(msg[key])
    
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(messages, f, ensure_ascii=False, indent=2)
    
    print(f"Saved {len(messages)} messages to {filename}")


def detect_media_type(message):
    if not message.media:
        return None
    
    if isinstance(message.media, MessageMediaPhoto):
        return 'photo'
    elif isinstance(message.media, MessageMediaDocument):
        # Could be video, audio, file, etc.
        return 'document'
    else:
        return 'other'


# ============ MAIN SCRAPER ============

async def scrape_channel(client, channel_username):
    print(f"\nScraping channel: @{channel_username}")
    
    try:
        # Get the channel entity
        channel = await client.get_entity(channel_username)
        
        # Build date constraints
        offset_date = None
        if UNTIL_DATE:
            offset_date = datetime.strptime(UNTIL_DATE, '%Y-%m-%d')
        
        since = None
        if SINCE_DATE:
            since = datetime.strptime(SINCE_DATE, '%Y-%m-%d')
        
        messages = []
        count = 0
        
        # Iterate through messages
        async for message in client.iter_messages(
            channel,
            limit=MESSAGE_LIMIT,
            offset_date=offset_date
        ):
            # Check since date
            if since and message.date.replace(tzinfo=None) < since:
                break
            
            # Build post URL
            post_url = f"https://t.me/{channel_username}/{message.id}" if channel_username else None
            
            # Extract sender info
            sender_username = None
            if message.sender:
                try:
                    sender_username = message.sender.username
                except AttributeError:
                    pass
            
            # Get reply count if available
            replies = 0
            if message.replies:
                replies = message.replies.replies
            
            msg_data = {
                'message_id': message.id,
                'date': message.date.replace(tzinfo=None) if message.date else None,
                'sender_id': message.sender_id,
                'sender_username': sender_username,
                'text': message.text or '',
                'media_type': detect_media_type(message),
                'views': message.views,
                'forwards': message.forwards,
                'replies': replies,
                'post_url': post_url,
                'is_pinned': message.pinned,
                'edit_date': message.edit_date.replace(tzinfo=None) if message.edit_date else None
            }
            
            messages.append(msg_data)
            count += 1
            
            if count % 50 == 0:
                print(f"  ... scraped {count} messages")
        
        print(f"Total messages scraped from @{channel_username}: {count}")
        
        # Save results
        filename = get_output_filename(channel_username, OUTPUT_FORMAT)
        if OUTPUT_FORMAT == 'csv':
            save_to_csv(messages, filename)
        else:
            save_to_json(messages, filename)
            
    except Exception as e:
        print(f"Error scraping @{channel_username}: {e}")


async def main():
    # Create the client
    client = TelegramClient('session_name', API_ID, API_HASH)
    
    # Start the client (will ask for phone code on first run)
    await client.start(phone=PHONE_NUMBER)
    
    # Verify authorization
    if not await client.is_user_authorized():
        print("User is not authorized. Check your phone number and code.")
        return
    
    print("Successfully connected to Telegram!")
    
    # Scrape each channel
    for channel in CHANNELS:
        await scrape_channel(client, channel)
    
    # Disconnect
    await client.disconnect()
    print("\nAll channels scraped successfully!")


if __name__ == '__main__':
    asyncio.run(main())