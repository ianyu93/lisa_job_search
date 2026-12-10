# Toronto job board

Filter Toronto listings from [e-Maple Canada](https://em-canada.com/?area=TO&cat=WO) and open the original posts. The site reads `site/jobs.json` and filters it in the browser. Location search uses the address, neighbourhood, or other text the post provides.

## Preview the site

```sh
python3 -m http.server 8000 --directory site
```

Open `http://localhost:8000`.

## Filter and sort by commute time

The board loads published commute estimates automatically. The nightly GitHub Action calculates them for a 5 p.m. departure on the next weekday and publishes only the travel minutes and the schedule date and time.

To use your own destination or departure time in your browser:

1. Set `COMMUTE_DESTINATION` locally to the destination address.
2. Run `python3 make_commute_file.py` from the repository root.
3. Open **別の通勤時間データを使う** below the job table and choose `.local/commute-times.json`.

The browser reads the file locally. The file contains estimated minutes from each matched worksite to the destination. It omits the destination itself. The default is the next weekday at 5 p.m. Toronto time. Use `--date` and `--departure` to compare a different shift.

The calculator uses Toronto civic addresses and scheduled TTC data. Add `--include-peel` to match explicit civic addresses in Mississauga and Brampton and include MiWay and Brampton Transit schedules. Walking and transfers are estimates. Offers with an ambiguous worksite or no scheduled route have no time.

Data sources include the [City of Toronto](https://open.toronto.ca/open-data-license/), [Peel Region civic addresses](https://data.peelregion.ca/datasets/RegionofPeel::address-points), [MiWay](https://www.mississauga.ca/miway-transit/developer-download/), and [Brampton Transit](https://www.arcgis.com/home/item.html?id=a355aabd5a8c490186bdce559c9c75fb).

## Refresh the listings on GitHub

1. Add `TYPESAFE_JEV_API_KEY`, `OPENAI_API_KEY`, and `COMMUTE_DESTINATION` as GitHub Actions repository secrets.
2. Set the GitHub Pages source to **GitHub Actions**.
3. Run the **Toronto job board** workflow to refresh or publish the site.

`COMMUTE_DESTINATION` accepts a Toronto address or a verified `latitude,longitude` pair. An optional `COMMUTE_WORKSITE_OVERRIDES` secret holds previously verified worksite hints. Each hint applies only to the recorded revision of its listing.

The workflow is scheduled daily at midnight Toronto time. It identifies an edited post by its existing e-Maple ID and a newer update timestamp. Jev votes three times on each new or edited post. Luna extracts the filter fields for posts with at least two yes votes. An approved edit replaces the existing listing, and an edit that no longer advertises a job removes it. The workflow saves and publishes any changes to the public listings and commute estimates.
