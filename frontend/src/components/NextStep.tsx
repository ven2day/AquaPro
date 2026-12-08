"use client";

import Link from "next/link";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ArrowRight, type LucideIcon } from "lucide-react";

interface Props {
  title: string;
  description: string;
  href: string;
  buttonText?: string;
  icon?: LucideIcon;
}

export function NextStep({ title, description, href, buttonText = "Go", icon: Icon }: Props) {
  return (
    <Card className="border-primary/25 bg-accent/40">
      <CardContent className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          {Icon && (
            <div className="p-2 rounded-lg bg-primary/15">
              <Icon className="h-4 w-4 text-primary" aria-hidden="true" />
            </div>
          )}
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wide text-primary">Next Step</p>
            <p className="font-medium text-sm">{title}</p>
            <p className="text-xs text-muted-foreground">{description}</p>
          </div>
        </div>
        <Link href={href} className="shrink-0">
          <Button size="sm">
            {buttonText} <ArrowRight className="h-3 w-3 ml-1" aria-hidden="true" />
          </Button>
        </Link>
      </CardContent>
    </Card>
  );
}
