import { HubRedirect } from "@/components/layout/HubRedirect";

export default function DhanRedirect() {
  return (
    <HubRedirect
      targetPath="/equity-portfolio-analysis"
      defaultTab="brokers"
      tabMap={{
        autosell: "autosell",
        auth: "brokers",
        movers: "/recommendations?tab=movers",
        cas: "/recommendations?tab=cas",
        news: "/news?tab=sentiment",
        stock: "/predictor?tab=ml_tech",
      }}
    />
  );
}
