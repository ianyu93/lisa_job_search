# Toronto job board

Filter Toronto listings from [e-Maple Canada](https://em-canada.com/?area=TO&cat=WO) and open the original posts. The site reads `site/jobs.json` and filters it in the browser. Location search uses the address, neighbourhood, or other text the post provides.

## Preview the site

```sh
python3 -m http.server 8000 --directory site
```

Open `http://localhost:8000`.

## Filter and sort by commute time

The board loads published commute estimates automatically. To refresh the website's minutes-only data, run `python3 make_commute_file.py --include-peel --public-output site/commute-times.json` with `COMMUTE_DESTINATION` set locally. Publish the new file with the site.

To use your own destination or departure time in your browser:

1. Set `COMMUTE_DESTINATION` locally to the destination address.
2. Run `python3 make_commute_file.py` from the repository root.
3. Open the job board. Select **Load commute times**, then choose `.local/commute-times.json`.

The browser reads the file locally. The file contains estimated minutes from each matched worksite to the destination. It omits the destination itself. The default is the next weekday at 5 p.m. Toronto time. Use `--date` and `--departure` to compare a different shift.

The calculator uses Toronto civic addresses and scheduled TTC data. Add `--include-peel` to match explicit civic addresses in Mississauga and Brampton and include MiWay and Brampton Transit schedules. Walking and transfers are estimates. Offers with an ambiguous worksite or no scheduled route have no time.

Data sources include the [City of Toronto](https://open.toronto.ca/open-data-license/), [Peel Region civic addresses](https://data.peelregion.ca/datasets/RegionofPeel::address-points), [MiWay](https://www.mississauga.ca/miway-transit/developer-download/), and [Brampton Transit](https://www.arcgis.com/home/item.html?id=a355aabd5a8c490186bdce559c9c75fb).

## Refresh the listings on GitHub

1. Add `TYPESAFE_JEV_API_KEY` and `OPENAI_API_KEY` as GitHub Actions repository secrets.
2. Set the GitHub Pages source to **GitHub Actions**.
3. Run the **Toronto job board** workflow to refresh or publish the site.

The workflow checks for new and updated Toronto posts at midnight and noon in Toronto. Jev votes three times per post. Luna extracts the filter fields for posts with at least two yes votes. The workflow commits `site/jobs.json` only when a new or updated offer changes it. The public JSON contains the fields used by the table and links back to the source posts.
