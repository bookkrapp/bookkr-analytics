// Services health / balance: are Bookkr's services up right now, and how much credit is left with each provider.
// Its own menu item (it used to be a tab of Tech & AI issues, /tech/services, which now redirects here).
import { PageHeader } from "../nav";
import { Services } from "./Quality";

export default function ServicesHealth() {
  return <><PageHeader path="/services" /><Services /></>;
}
