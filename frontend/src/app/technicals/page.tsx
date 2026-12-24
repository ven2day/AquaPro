import { HubRedirect } from "@/components/layout/HubRedirect";

export default function TechnicalsRedirect() {
  return (
    <HubRedirect
      targetPath="/predictor"
      defaultTab="ml_tech"
      forwardSymbol
      tabMap={{ sr: "ml_tech", indicators: "ml_tech", guard: "ml_tech" }}
    />
  );
}
