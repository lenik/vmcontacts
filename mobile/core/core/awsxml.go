// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"bytes"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"net/url"
	"regexp"
	"strings"
)

type awsImage struct {
	ImageId         string `json:"ImageId" xml:"imageId"`
	Name            string `json:"Name" xml:"name"`
	Description     string `json:"Description" xml:"description"`
	PlatformDetails string `json:"PlatformDetails" xml:"platformDetails"`
	Platform        string `json:"Platform" xml:"platform"`
}

type awsImagesJSON struct {
	Images []awsImage `json:"Images"`
}

type awsImagesXML struct {
	Images []awsImage `xml:"imagesSet>item"`
}

type awsInstXML struct {
	InstanceId       string `xml:"instanceId"`
	InstanceType     string `xml:"instanceType"`
	ImageId          string `xml:"imageId"`
	PublicIpAddress  string `xml:"ipAddress"`
	PublicDnsName    string `xml:"dnsName"`
	PrivateIpAddress string `xml:"privateIpAddress"`
	PlatformDetails  string `xml:"platformDetails"`
	Platform         string `xml:"platform"`
	VpcId            string `xml:"vpcId"`
	State            struct {
		Name string `xml:"name"`
	} `xml:"instanceState"`
	Placement struct {
		AvailabilityZone string `xml:"availabilityZone"`
	} `xml:"placement"`
	Tags []struct {
		Key   string `xml:"key"`
		Value string `xml:"value"`
	} `xml:"tagSet>item"`
	NetworkInterfaces []struct {
		NetworkInterfaceId string `xml:"networkInterfaceId"`
		PrivateIpAddress   string `xml:"privateIpAddress"`
		Association        struct {
			PublicIp string `xml:"publicIp"`
		} `xml:"association"`
		PrivateIpAddresses []struct {
			PrivateIpAddress string `xml:"privateIpAddress"`
			Association      struct {
				PublicIp string `xml:"publicIp"`
			} `xml:"association"`
		} `xml:"privateIpAddressesSet>item"`
	} `xml:"networkInterfaceSet>item"`
}

type awsDescXML struct {
	Reservations []struct {
		Instances []awsInstXML `xml:"instancesSet>item"`
	} `xml:"reservationSet>item"`
	NextToken string `xml:"nextToken"`
}

func decodeAWSInstances(b []byte) (awsDesc, error) {
	var d awsDesc
	trim := bytes.TrimSpace(b)
	if len(trim) > 0 && trim[0] == '{' {
		err := json.Unmarshal(trim, &d)
		return d, err
	}
	var x awsDescXML
	if err := xml.Unmarshal(trim, &x); err != nil {
		return d, err
	}
	d.NextToken = x.NextToken
	for _, r := range x.Reservations {
		var insts []awsInst
		for _, i := range r.Instances {
			inst := awsInst{
				InstanceId: i.InstanceId, InstanceType: i.InstanceType, ImageId: i.ImageId,
				PublicIpAddress: i.PublicIpAddress, PublicDnsName: i.PublicDnsName,
				PrivateIpAddress: i.PrivateIpAddress, PlatformDetails: i.PlatformDetails,
				Platform: i.Platform, VpcId: i.VpcId,
			}
			inst.State.Name = i.State.Name
			inst.Placement.AvailabilityZone = i.Placement.AvailabilityZone
			for _, t := range i.Tags {
				inst.Tags = append(inst.Tags, struct{ Key, Value string }{t.Key, t.Value})
			}
			for _, n := range i.NetworkInterfaces {
				nic := struct {
					NetworkInterfaceId string
					PrivateIpAddress   string
					Association        struct{ PublicIp string }
					PrivateIpAddresses []struct {
						PrivateIpAddress string
						Association      struct{ PublicIp string }
					}
				}{NetworkInterfaceId: n.NetworkInterfaceId, PrivateIpAddress: n.PrivateIpAddress}
				nic.Association.PublicIp = n.Association.PublicIp
				for _, a := range n.PrivateIpAddresses {
					addr := struct {
						PrivateIpAddress string
						Association      struct{ PublicIp string }
					}{PrivateIpAddress: a.PrivateIpAddress}
					addr.Association.PublicIp = a.Association.PublicIp
					nic.PrivateIpAddresses = append(nic.PrivateIpAddresses, addr)
				}
				inst.NetworkInterfaces = append(inst.NetworkInterfaces, nic)
			}
			insts = append(insts, inst)
		}
		d.Reservations = append(d.Reservations, struct {
			Instances []awsInst `json:"Instances"`
		}{Instances: insts})
	}
	return d, nil
}

func decodeAWSImages(b []byte) ([]awsImage, error) {
	trim := bytes.TrimSpace(b)
	if len(trim) > 0 && trim[0] == '{' {
		var d awsImagesJSON
		if err := json.Unmarshal(trim, &d); err != nil {
			return nil, err
		}
		return d.Images, nil
	}
	var x awsImagesXML
	if err := xml.Unmarshal(trim, &x); err != nil {
		return nil, err
	}
	return x.Images, nil
}

func (p *aws) describeImages(region string, ids []string) (map[string]awsImage, error) {
	found := map[string]awsImage{}
	if len(ids) == 0 {
		return found, nil
	}
	id, secret, _, _ := p.key()
	extra := url.Values{}
	if id == "" || secret == "" {
		extra["ImageIds"] = ids
	} else {
		for i, image := range ids {
			extra.Set(fmt.Sprintf("ImageId.%d", i+1), image)
		}
	}
	b, err := p.call("DescribeImages", region, extra)
	if err != nil {
		return found, err
	}
	imgs, err := decodeAWSImages(b)
	if err != nil {
		return found, err
	}
	for _, img := range imgs {
		found[img.ImageId] = img
	}
	return found, nil
}

var copiedAMI = regexp.MustCompile(`(?i)(?:Copied|SourceAmi)\s+(ami-[0-9a-f]+)(?:\s+from\s+|\s+in\s+)?([a-z0-9-]+)?`)

func (p *aws) fillImages(ms []*Machine, region string) {
	ids := []string{}
	seen := map[string]bool{}
	for _, m := range ms {
		id := m.Metadata["image_id"]
		if id == "" && strings.HasPrefix(m.Metadata["image"], "ami-") {
			id = m.Metadata["image"]
			m.Metadata["image_id"] = id
		}
		if id != "" && !seen[id] {
			seen[id] = true
			ids = append(ids, id)
		}
	}
	images, err := p.describeImages(region, ids)
	if err != nil {
		images = map[string]awsImage{}
		for _, id := range ids {
			one, e := p.describeImages(region, []string{id})
			if e == nil {
				for k, v := range one {
					images[k] = v
				}
			}
		}
	}
	for _, m := range ms {
		img, ok := images[m.Metadata["image_id"]]
		if !ok {
			continue
		}
		hints := []string{m.OS, img.Name, img.Description, img.PlatformDetails, img.Platform, m.Name}
		if src := copiedAMI.FindStringSubmatch(img.Description); src != nil {
			originRegion := src[2]
			if originRegion == "" {
				originRegion = region
			}
			if origin, err := p.describeImages(originRegion, []string{src[1]}); err == nil {
				if o, ok := origin[src[1]]; ok {
					hints = append(hints, o.Name, o.Description, o.PlatformDetails, o.Platform)
					if o.Name != "" {
						m.Metadata["image_origin"] = o.Name
					}
				}
			}
		}
		label := or(img.Name, or(img.Description, m.Metadata["image_id"]))
		if origin := m.Metadata["image_origin"]; origin != "" && (img.Name == "" || img.Name == m.Metadata["image_id"]) {
			label = origin
		}
		m.Metadata["image"] = label
		if img.Description != "" {
			m.Metadata["image_description"] = img.Description
		}
		if name := or(m.Metadata["image_origin"], img.Name); name != "" {
			m.Metadata["image_name"] = name
		}
		m.OS = guessOS(hints...)
	}
}
