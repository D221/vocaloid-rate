# Vocaloid Rate

> **Web Version:** Access the application at [vocaloid-rate.vercel.app](https://vocaloid-rate.vercel.app/).  
> **Demo login** - demo@example.com - demo
>
> - **Note on Performance:** The web version may be significantly slower than running the application locally via the downloadable `.exe` due to cloud database latency.
> - **User Accounts:** You can create an account and log in. Passwords are securely hashed and encrypted.
> - **Privacy:** Emails are only used as usernames; we do not send any emails (including password resets). You can use a dummy email address if you prefer.

![Vocaloid Rate Screenshot](assets/hero_main_night.png)

Vocaloid Rate is a personal, self-hosted web application for tracking, rating, and exploring Vocaloid music rankings. It pulls chart data from [Vocaloard](https://vocaloard.injpok.tokyo/en/) and adds extra song details from [VocaDB](https://vocadb.net/), giving you a clean interface to manage your rated tracks and playlists.

It is built with Python/FastAPI on the backend and vanilla JavaScript with Tailwind CSS on the frontend.

For the current backend/module layout after the FastAPI refactor, see [STRUCTURE.md](https://github.com/d221/vocaloid-rate/blob/main/STRUCTURE.md).

## Features

- **Track Table:** Browse the latest Top 300 Vocaloid tracks with sorting, filtering, rank changes, and rank history.
- **Personal Ratings & Notes:** Rate songs from 1 to 10 and add personal notes.
- **Filtering:** Search by title, producer, or voicebank; filter by rating status, chart status, score, or tag.
- **Recently Added:** See tracks published in the last 30 days, newest first.
- **Chart Movers:** Track the biggest rises, falls, new entries, and drop-outs over the last week, month, or three months.
- **Historical Rankings:** View the chart as it stood on any recorded date.
- **Explore:** Producer pages with profiles and discographies, voicebank and tag pages, and detailed track pages with related songs, albums, and lyrics.
- **Recommendations:** Discover unrated tracks based on the producers and voicebanks you already rate.
- **Playlists:** Create and reorder personal playlists, and import or export single or all playlists.
- **Rated Tracks Dashboard:** See your average and median ratings, top producers and voicebanks, and rating distribution.
- **Public Profiles:** Share your ratings, stats, and playlists on a public page.
- **RSS Feeds:** Follow newly charted tracks overall or by producer.
- **Backup & Export:** Download your ratings as a JSON backup or a CSV file.
- **Music Player:** Play audio or embedded videos with shuffle, repeat, volume, and lyrics.
- **Themes & Layout:** Light, Dark, Night, and Black themes, slim mode, responsive design, and English/Japanese support.

### Discovery

![Recommendations](assets/recommendations_light.png)

The discovery page helps you find new music with bias controls to tailor suggestions to your taste.

### Personalization

![Profile Stats](assets/profile_stats_night.png)

Your profile page shows detailed statistics including average ratings, top producers and voicebanks, and an interactive rating distribution chart.

<details>
<summary><strong>Click to see more screenshots</strong></summary>

### Guest Experience

![Guest View](assets/hero_guest_light.png)

### Entity Pages

![Entity View](assets/entity_view_light.png)

### Rated Tracks Dashboard

![Rated Tracks](assets/rated.png)

### Embed Playback

![Embed View](assets/embeds.png)

### Lyrics

![Lyrics](assets/lyrics.png)

### Slim Mode

![Slim Mode](assets/slim_mode_light.png)

### Mobile UI

![Mobile UI](assets/mobile_ui_night.png)

</details>

## Deployment Options

Vocaloid Rate supports two primary deployment modes:

### 1. Self-Hosted (SQLite)

This is the default mode, ideal for local use or hosting on a private server (e.g., via Docker).

- **Database:** SQLite (stored in `data/tracks.db`).
- **Setup:** Just run the application. No additional configuration is required.
- **Persistent Data:** Ensure the `data` directory is persisted.

### 2. Cloud Deployment (Vercel + Postgres)

The application is pre-configured for deployment on Vercel using a PostgreSQL database (e.g., Vercel Postgres, Supabase, or Railway).

- **Database:** PostgreSQL (or any other DB supported by SQLAlchemy).
- **Environment Variables:**
  - `DATABASE_URL`: Your database connection string.
  - `SECRET_KEY`: A long, random secret used to secure logins.
  - `CRON_SECRET`: (Optional) Protects the scheduled jobs.
  - `PUBLIC_BASE_URL`: (Optional) Public URL used in sitemaps and feeds.
- **Vercel Setup:**
  - Connect your repository to Vercel.
  - Add the environment variables in the Vercel dashboard.
  - Database updates run automatically as part of the scheduled scrape job.

---

## Installation (for End-Users)

This application is designed to be easy to run on your personal computer. No technical knowledge of Python or Docker is required.

### 1. Download the Latest Release

Go to the [**Releases Page**](https://github.com/D221/vocaloid-rate/releases/latest) on GitHub.

- For **Windows**, download the `vocaloid-rate-windows.zip` file.
- For **macOS**, download the `vocaloid-rate-macos.zip` file.
- For **Linux**, download the `vocaloid-rate-linux.zip` file.

### 2. Extract the ZIP File

Unzip the downloaded file to a permanent location on your computer (e.g., your Desktop or a folder in your user directory).

### 3. Run the Application

- **On Windows:** Double-click the **`vocaloid-rate.exe`** file.
- **On macOS / Linux:** Double-click the **`vocaloid-rate`** binary file. (On first run, you may need to right-click and choose "Open" to bypass security warnings).

A terminal window will open, and after a moment, your default web browser will automatically open to `http://localhost:8000`. The application is now running.

### 4. Stop the Application

To stop the server, simply close the terminal window that opened in the previous step.

## Advanced Installation (Docker)

For users familiar with Docker, you can run the application using the pre-built image from the GitHub Container Registry.

### 1. Create `docker-compose.yml`

```yaml
services:
  web:
    image: ghcr.io/d221/vocaloid-rate:latest
    ports:
      - "8000:8000"
    volumes:
      - ./data:/app/data
    restart: unless-stopped
```

### 2. Run the Container

```bash
docker compose up -d
```

### 3. Access the Application:

- The application will be available at `http://localhost:8000`.
  > **Important:** You must use `localhost` and not the IP address `127.0.0.1`. Using the IP address will cause the YouTube video embeds to fail due to API security policies.

### 4. How to Stop:

```bash
docker compose down
```

## Development Setup

This project uses a Python/FastAPI backend and a JavaScript frontend with a full build system. To contribute or modify the code, you will need both Python and a Node.js-compatible runtime like Node.js or Bun.

### Prerequisites

- **Python 3.10+** (3.13 recommended) and **uv**.
- **Bun** (recommended) or Node.js/npm.

### 1. Clone the Repository

```bash
git clone https://github.com/D221/vocaloid-rate
cd vocaloid-rate
```

### 2. Install Dependencies

First, create a Python virtual environment and install the required packages.

```bash
# Install uv (macOS/Linux)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install uv (Windows)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# Install Python packages
uv sync --all-groups
```

Next, install the Node.js development dependencies. This will also set up the pre-commit hooks via Husky.

```bash
# Using Bun (recommended)
bun install

# Or using npm
npm install
```

### 3. Running the Development Environment

The development environment requires three processes to run concurrently: the FastAPI server, the Tailwind CSS compiler, and the JavaScript minifier. The project is configured to handle all of this with a single command.

Open your terminal and run:

```bash
# Standard dev mode (uses environment variables)
bun run dev

# Or force local SQLite mode (ignores DATABASE_URL)
bun run dev:local
```

This command uses `concurrently` to:

1.  Start the FastAPI backend server with **hot-reloading**.
2.  Start the Tailwind compiler in **watch mode**, which automatically builds and minifies `app.css` on any change.
3.  Start a file watcher (`chokidar`) that automatically runs `terser` to build and minify all `*.min.js` files whenever you save a source `.js` file.

Once running, access the application at `http://localhost:8000`. You can now edit your source `.py`, `.js`, and `input.css` files, and all changes will be reflected automatically.

### 4. Code Formatting and Linting

This project uses Prettier, ESLint, and Ruff to ensure a consistent code style. These are configured to run automatically before each commit using Husky and `lint-staged`.

You can also run them manually:

- **Format all files:** `bun run format`
- **Check for linting errors:** `bun run lint`
- **Attempt to automatically fix linting errors:** `bun run lint:fix`
- **Run tests:** `bun run test` (or `uv run pytest`)
- **Build assets:** `bun run build`

## Production and Release

### Building for Production

To create a production-ready build of all static assets (minified CSS and JavaScript), run the following command:

```bash
bun run build
```

### Creating a Distributable Release

To bundle the entire application into a simple, self-contained `.zip` file for end-users who do not have Python or Node.js installed, run the release script:

```bash
bun run release
```

This fully automated process will:

1.  Run the `build` command to generate production assets.
2.  Use `PyInstaller` to bundle the FastAPI application and a Python interpreter into a single executable.
3.  Clean up unnecessary source files (like `input.css` and non-minified `.js` files) from the final package.
4.  Create a `vocaloid-rate-release.zip` file in dist directory, containing the executable and all necessary files for an end-user to run the application.

## APIs Used

This project integrates with several external APIs to provide its features.

- **[Vocaloard](https://vocaloard.injpok.tokyo/en/):** The main source of song data. The app reads the Top 300 rankings directly from this site.

- **[VocaDB](https://vocadb.net/):** Adds song details such as lyrics, tags, albums, related songs, and artist profiles.

- **[YouTube](https://www.youtube.com/):** Powers the embedded video player.

- **[Bluesky](https://bsky.app/):** Optional scheduled bot that posts daily chart highlights.
