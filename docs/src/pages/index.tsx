import type { ReactNode } from "react";
import clsx from "clsx";
import Link from "@docusaurus/Link";
import useDocusaurusContext from "@docusaurus/useDocusaurusContext";
import Layout from "@theme/Layout";
import Heading from "@theme/Heading";
import ImageGallery from "react-image-gallery";
import type { GalleryItem } from "react-image-gallery";
import "react-image-gallery/styles/image-gallery.css";

import styles from "./index.module.css";

import DownloadButton from "@site/src/components/DownloadButton/DownloadButton";

const images: GalleryItem[] = [
  {
    original: "/vocaloid-rate/img/main.png",
    thumbnail: "/vocaloid-rate/img/main.png",
    description: "Main page screenshot",
  },
  {
    original: "/vocaloid-rate/img/embeds.png",
    thumbnail: "/vocaloid-rate/img/embeds.png",
    description: "Embeds screenshot",
  },
  {
    original: "/vocaloid-rate/img/filter.png",
    thumbnail: "/vocaloid-rate/img/filter.png",
    description: "Filter functionality screenshot",
  },
  {
    original: "/vocaloid-rate/img/ratings.png",
    thumbnail: "/vocaloid-rate/img/ratings.png",
    description: "Ratings page screenshot",
  },
  {
    original: "/vocaloid-rate/img/playlists.png",
    thumbnail: "/vocaloid-rate/img/playlists.png",
    description: "Playlists page screenshot",
  },
  {
    original: "/vocaloid-rate/img/playlist-edit.png",
    thumbnail: "/vocaloid-rate/img/playlist-edit.png",
    description: "Playlist edit page screenshot",
  },
  {
    original: "/vocaloid-rate/img/options.png",
    thumbnail: "/vocaloid-rate/img/options.png",
    description: "Options page screenshot",
  },
  {
    original: "/vocaloid-rate/img/mobile.png",
    thumbnail: "/vocaloid-rate/img/mobile.png",
    description: "Mobile view screenshot",
  },
];

function HomepageHeader() {
  const { siteConfig } = useDocusaurusContext();
  return (
    <header className={clsx("hero hero--primary", styles.heroBanner)}>
      <div className="container">
        <Heading as="h1" className="hero__title">
          {siteConfig.title}
        </Heading>
        <p className="hero__subtitle">{siteConfig.tagline}</p>
      </div>
    </header>
  );
}

function renderImage(item: GalleryItem) {
  return (
    <div className={styles["image-gallery-image"]}>
      <img src={item.original} alt={item.description} />
      {item.description && (
        <span className={styles["image-gallery-description"]}>
          {item.description}
        </span>
      )}
    </div>
  );
}

export default function Home(): ReactNode {
  const { siteConfig } = useDocusaurusContext();
  return (
    <Layout
      title={`${siteConfig.title}`}
      description="Track, rate, and explore Vocaloid music rankings with a personal, self-hosted web app."
    >
      <HomepageHeader />
      <main>
        <section className="margin-vert--lg container">
          <div className={styles.center}>
            <DownloadButton />
          </div>
        </section>

        <section className="margin-vert--lg container">
          <h2>About the Project</h2>
          <p>
            Vocaloid Rate is a personal, self-hosted web application for
            tracking, rating, and exploring Vocaloid music rankings. It pulls
            chart data from{" "}
            <a href="https://vocaloard.injpok.tokyo/en/">Vocaloard</a> and adds
            extra song details from <a href="https://vocadb.net/">VocaDB</a>,
            giving you a clean interface to manage your rated tracks and
            playlists.
          </p>
          <p>
            It is built with Python/FastAPI on the backend and vanilla
            JavaScript with Tailwind CSS on the frontend.
          </p>
          <h3>Features</h3>
          <ul>
            <li>
              <strong>Track Table:</strong> Browse the latest Top 300 Vocaloid
              tracks with sorting, filtering, rank changes, and rank history.
            </li>
            <li>
              <strong>Personal Ratings &amp; Notes:</strong> Rate songs from 1
              to 10 and add personal notes.
            </li>
            <li>
              <strong>Filtering:</strong> Search by title, producer, or
              voicebank; filter by rating status, chart status, score, or tag.
            </li>
            <li>
              <strong>Recently Added:</strong> See tracks published in the last
              30 days, newest first.
            </li>
            <li>
              <strong>Chart Movers &amp; History:</strong> Track the biggest
              rises, falls, new entries, and drop-outs, or view the chart as it
              stood on any recorded date.
            </li>
            <li>
              <strong>Explore:</strong> Producer, voicebank, and tag pages, plus
              detailed track pages with related songs, albums, and lyrics.
            </li>
            <li>
              <strong>Recommendations:</strong> Discover unrated tracks based on
              the producers and voicebanks you already rate.
            </li>
            <li>
              <strong>Playlists:</strong> Create and reorder personal playlists,
              and import or export single or all playlists.
            </li>
            <li>
              <strong>Rated Tracks Dashboard:</strong> See your average and
              median ratings, top producers and voicebanks, and rating
              distribution.
            </li>
            <li>
              <strong>Public Profiles:</strong> Share your ratings, stats, and
              playlists on a public page.
            </li>
            <li>
              <strong>RSS &amp; Backup:</strong> Follow newly charted tracks by
              RSS, and download your ratings as JSON or CSV.
            </li>
            <li>
              <strong>Music Player:</strong> Play audio or embedded videos with
              shuffle, repeat, volume, and lyrics.
            </li>
            <li>
              <strong>Themes &amp; Layout:</strong> Light, Dark, Night, and
              Black themes, slim mode, responsive design, and English/Japanese
              support.
            </li>
          </ul>
        </section>

        <section className="margin-vert--lg container">
          <h2>Installation</h2>
          <ol>
            <li>
              <strong>Download the Latest Release:</strong> Click the "Download"
              button above.
            </li>
            <li>
              <strong>Extract the ZIP File:</strong> Unzip the downloaded file
              to a permanent location on your computer.
            </li>
            <li>
              <strong>Run the Application:</strong> Double-click the{" "}
              <code>vocaloid-rate.exe</code> (Windows) or{" "}
              <code>vocaloid-rate</code> (macOS/Linux) file.
            </li>
            <li>
              <strong>Stop the Application:</strong> To stop the server, simply
              close the terminal window.
            </li>
          </ol>
        </section>

        <section className="margin-vert--lg container">
          <h2>Screenshots</h2>
          <ImageGallery items={images} renderItem={renderImage} />
        </section>
      </main>
    </Layout>
  );
}
